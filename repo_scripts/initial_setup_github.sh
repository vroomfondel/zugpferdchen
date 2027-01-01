#!/bin/bash
# Creates and configures the GitHub repo and its secrets, settings come from include.local.sh.
# Taken from ../littlessollm/repo_scripts/initial_setup_github.sh.
#
# No registry secret is set: a CI job can push to ghcr.io with the built-in
# GITHUB_TOKEN (permissions: packages: write).
# Package visibility is set in the GitHub UI after the first push.

set -uo pipefail

cd "$(dirname "$0")" || exit 2

# ---------------------------------------------------------------------------
# Logging helpers
# ---------------------------------------------------------------------------
if [[ -t 1 ]]; then
  _C_INFO=$'\033[0;34m'; _C_OK=$'\033[0;32m'; _C_WARN=$'\033[0;33m'; _C_ERR=$'\033[0;31m'; _C_OFF=$'\033[0m'
else
  _C_INFO=''; _C_OK=''; _C_WARN=''; _C_ERR=''; _C_OFF=''
fi
info() { printf '%s[INFO]%s %s\n' "$_C_INFO" "$_C_OFF" "$*"; }
ok()   { printf '%s[ OK ]%s %s\n' "$_C_OK"   "$_C_OFF" "$*"; }
warn() { printf '%s[WARN]%s %s\n' "$_C_WARN" "$_C_OFF" "$*" >&2; }
err()  { printf '%s[FAIL]%s %s\n' "$_C_ERR"  "$_C_OFF" "$*" >&2; }

source ./include.sh

# ---------------------------------------------------------------------------
# Required variables
# ---------------------------------------------------------------------------
missing=()
for var in GHREPO GIST_TOKEN REPO_PRIV_TOKEN; do
  [[ -n "${!var:-}" ]] || missing+=("$var")
done
if (( ${#missing[@]} )); then
  err "Missing required variables (include.local.sh?): ${missing[*]}"
  exit 3
fi

# ---------------------------------------------------------------------------
# Optional, non-fatal GHCR token check, one probe per image of this repo
# ---------------------------------------------------------------------------
if [[ ! -f check_ghcr_token.py ]]; then
  info "No check_ghcr_token.py, skipping the token check."
elif [[ -n "${GHCR_TOKEN:-}" && -n "${GHCR_USER:-}" ]]; then
  for image in zugpferdchen/web zugpferdchen/kosit; do
    info "Checking the GHCR token of '$GHCR_USER' for '$image' ..."
    if python3 ./check_ghcr_token.py "$GHCR_USER" "$GHCR_TOKEN" --owner "${GHREPO%%/*}" --image "$image"; then
      ok "GHCR token is valid for '$image'."
    else
      warn "GHCR token check failed for '$image' (continuing)."
    fi
  done
else
  info "GHCR_TOKEN/GHCR_USER not set, skipping the token check."
fi

# Private unless include.local.sh explicitly says otherwise.
if [[ "${GH_REPO_PUBLIC:-false}" == "true" ]]; then
  GH_VISIBILITY="--public"
else
  GH_VISIBILITY="--private"
fi

# ---------------------------------------------------------------------------
# Public gist for the clone count badges, created if GIST_ID is empty
# ---------------------------------------------------------------------------
if [[ -z "${GIST_ID:-}" ]]; then
  REPO_SHORT="${GHREPO##*/}"
  GIST_DESC="$REPO_SHORT clone tracking"

  info "GIST_ID not set, looking for or creating a gist (description: '$GIST_DESC') ..."

  EXISTING_GIST_ID=$(GH_TOKEN="$GIST_TOKEN" gh gist list --public -L 100 \
    | grep -F "$GIST_DESC" | head -1 | cut -f1)

  if [[ -n "$EXISTING_GIST_ID" ]]; then
    GIST_ID="$EXISTING_GIST_ID"
    ok "Found existing gist: $GIST_ID"
  else
    HIST_FILE="/tmp/${REPO_SHORT}_clone_history.json"
    BADGE_FILE="/tmp/${REPO_SHORT}_clone_count.json"
    WEB_BADGE_FILE="/tmp/${REPO_SHORT}_ghcr_web.json"
    KOSIT_BADGE_FILE="/tmp/${REPO_SHORT}_ghcr_kosit.json"
    echo '{}' > "$HIST_FILE"
    # shields.io shows "invalid response" until the badge files hold a valid endpoint schema.
    echo '{"schemaVersion":1,"label":"Clones","message":"n/a","color":"lightgrey","namedLogo":"github","logoColor":"white"}' > "$BADGE_FILE"
    echo '{"schemaVersion":1,"label":"web pulls","message":"n/a","color":"lightgrey","namedLogo":"github","logoColor":"white"}' > "$WEB_BADGE_FILE"
    echo '{"schemaVersion":1,"label":"kosit pulls","message":"n/a","color":"lightgrey","namedLogo":"github","logoColor":"white"}' > "$KOSIT_BADGE_FILE"

    GIST_URL=$(GH_TOKEN="$GIST_TOKEN" gh gist create --public --desc "$GIST_DESC" \
      "$HIST_FILE" "$BADGE_FILE" "$WEB_BADGE_FILE" "$KOSIT_BADGE_FILE")
    GIST_ID="${GIST_URL##*/}"
    rm -f "$HIST_FILE" "$BADGE_FILE" "$WEB_BADGE_FILE" "$KOSIT_BADGE_FILE"

    if [[ -n "$GIST_ID" ]]; then
      ok "Gist created: $GIST_URL (ID: $GIST_ID)"
    else
      err "Could not create the gist, no ID in '$GIST_URL'."
      exit 4
    fi
  fi

  if grep -q '^GIST_ID=' include.local.sh; then
    sed -i "s|^GIST_ID=.*|GIST_ID=\"$GIST_ID\"|" include.local.sh
  else
    printf '\nGIST_ID="%s"\n' "$GIST_ID" >> include.local.sh
  fi
  PERSISTED=$(grep -oP '^GIST_ID="?\K[^"]+' include.local.sh | head -1)
  if [[ "$PERSISTED" == "$GIST_ID" ]]; then
    ok "GIST_ID saved to include.local.sh."
  else
    err "GIST_ID not saved correctly to include.local.sh (found: '${PERSISTED:-<empty>}')."
  fi
else
  info "GIST_ID already set: $GIST_ID"
fi

# ---------------------------------------------------------------------------
# GIST_ID default in update_badge.py, if that script exists
# ---------------------------------------------------------------------------
if [[ -f update_badge.py ]]; then
  CURRENT_GIST_DEFAULT=$(grep -oP 'os\.environ\.get\("GIST_ID",\s*"\K[^"]*' update_badge.py | head -1)
  if [[ "$CURRENT_GIST_DEFAULT" == "$GIST_ID" ]]; then
    info "update_badge.py: GIST_ID default is already '$GIST_ID'."
  else
    sed -i -E "s#(os\.environ\.get\(\"GIST_ID\",[[:space:]]*\")[^\"]*(\")#\1${GIST_ID}\2#" update_badge.py
    NEW_DEFAULT=$(grep -oP 'os\.environ\.get\("GIST_ID",\s*"\K[^"]*' update_badge.py | head -1)
    if [[ "$NEW_DEFAULT" == "$GIST_ID" ]]; then
      ok "update_badge.py: GIST_ID default updated ('${CURRENT_GIST_DEFAULT:-<empty>}' -> '$GIST_ID')."
    else
      err "update_badge.py: replacement failed (still '${NEW_DEFAULT:-<empty>}')."
    fi
  fi
fi

# ---------------------------------------------------------------------------
# Gist ID in the badge URLs of the README
# ---------------------------------------------------------------------------
if grep -qF "/$GIST_ID/raw/" ../README.md; then
  info "README.md: badge URLs already use the gist."
else
  sed -i -E "s#(gist\.githubusercontent\.com/[^/]+/)[^/]+(/raw/)#\1${GIST_ID}\2#g" ../README.md
  if grep -qF "/$GIST_ID/raw/" ../README.md; then
    ok "README.md: gist ID set in the badge URLs."
  else
    err "README.md: no badge URL with the gist ID."
  fi
fi

# ---------------------------------------------------------------------------
# GitHub repo
# ---------------------------------------------------------------------------
if gh repo view "$GHREPO" &>/dev/null; then
  info "GitHub repo already exists: $GHREPO"
else
  if gh repo create "$GHREPO" "$GH_VISIBILITY"; then
    ok "GitHub repo created: $GHREPO ($GH_VISIBILITY)"
  else
    err "Could not create the GitHub repo: $GHREPO"
    exit 5
  fi
fi

# ---------------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------------
set_secret() {
  local name="$1" value="$2"
  if [[ -z "$value" ]]; then
    warn "Secret '$name' is empty, skipped."
    return 1
  fi
  if gh secret set "$name" --body "$value" --repo "$GHREPO" >/dev/null; then
    ok "Secret set: $name"
  else
    err "Could not set secret: $name"
    return 1
  fi
}

failed=0
set_secret GIST_ID         "${GIST_ID:-}"         || failed=1
set_secret GIST_TOKEN      "${GIST_TOKEN:-}"      || failed=1
set_secret REPO_PRIV_TOKEN "${REPO_PRIV_TOKEN:-}" || failed=1

# REPO_TOKEN is only needed locally.
if (( failed )); then
  err "Setup finished with errors."
  exit 6
fi
info "Setup finished."

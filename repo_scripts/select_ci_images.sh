#!/bin/bash
# Prints the images buildmultiarchandpush.yml has to build, as a JSON matrix.
# MANUAL=true takes BUILD_WEB/BUILD_KOSIT, otherwise an image is built if its files
# changed since the commit in the revision label of the published :latest.
set -euo pipefail

cd "$(dirname "$(realpath "$0")")/.."

# Everything the web image is built from, keep in sync with .dockerignore.
WEB_PATHS=(Dockerfile .dockerignore zugpferdchen requirements.txt pyproject.toml README_pypi.md LICENSE.md)
KOSIT_PATHS=(kosit)

published_revision() {
  docker buildx imagetools inspect "ghcr.io/${REGISTRY_OWNER,,}/$1:latest" --format '{{json .Image}}' \
    | jq -r '."linux/amd64".config.Labels["org.opencontainers.image.revision"] // empty'
}

# Anything unknown (no image yet, local build without label, rewritten history) counts as changed.
changed() {
  local image="$1" revision
  shift
  revision="$(published_revision "${image}" 2>/dev/null)" || revision=""
  if [[ -z "${revision}" ]] || ! git cat-file -e "${revision}^{commit}" 2>/dev/null; then
    echo "${image}: published revision unknown, building" >&2
    return 0
  fi
  if git diff --quiet "${revision}" HEAD -- "$@"; then
    echo "${image}: unchanged since ${revision}" >&2
    return 1
  fi
  echo "${image}: changed since ${revision}, building" >&2
}

web=false
kosit=false
if [[ "${MANUAL:-false}" == "true" ]]; then
  web="${BUILD_WEB:-false}"
  kosit="${BUILD_KOSIT:-false}"
else
  if changed zugpferdchen/web "${WEB_PATHS[@]}"; then web=true; fi
  if changed zugpferdchen/kosit "${KOSIT_PATHS[@]}"; then kosit=true; fi
fi

jq -cn --argjson web "${web}" --argjson kosit "${kosit}" '
  [ (if $web then {name: "zugpferdchen/web", context: "."} else empty end),
    (if $kosit then {name: "zugpferdchen/kosit", context: "kosit"} else empty end) ]'

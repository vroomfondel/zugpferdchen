# Sourced first so that the defaults below only fill what it leaves unset.
if [ -e "$(dirname "${BASH_SOURCE[0]}")/include.local.sh" ]; then
  source "$(dirname "${BASH_SOURCE[0]}")/include.local.sh"
fi

REMOTE_ARM64_CONNECTION="${REMOTE_ARM64_CONNECTION:-}"
REMOTE_ARM64_SSH_IDENTITY="${REMOTE_ARM64_SSH_IDENTITY:-${HOME}/.ssh/id_podman}"

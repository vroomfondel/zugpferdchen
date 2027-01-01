#!/bin/bash
set -euo pipefail

#=============================================================================
# CONFIGURATION
#=============================================================================
IMAGE_NAME="zugpferdchen/web"
IMAGE_TAG="latest"
REGISTRY="ghcr.io"
OWNER="vroomfondel"

EXTRA_BUILD_ARGS=""
#=============================================================================

SCRIPT_DIR="$(dirname "$(realpath "$0")")"
REPO_ROOT="$(dirname "${SCRIPT_DIR}")"
# Directory with the Dockerfile, also the build context.
IMAGE_DIR="${REPO_ROOT}"
export IMAGE_DIR IMAGE_NAME IMAGE_TAG REGISTRY OWNER EXTRA_BUILD_ARGS

exec "${SCRIPT_DIR}/build-container-multiarch.sh" "$@"

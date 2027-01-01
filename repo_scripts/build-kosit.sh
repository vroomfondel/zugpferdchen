#!/bin/bash
set -euo pipefail

#=============================================================================
# CONFIGURATION
#=============================================================================
IMAGE_NAME="zugpferdchen/kosit"
IMAGE_TAG="latest"
REGISTRY="ghcr.io"
OWNER="vroomfondel"

# Validator and XRechnung configuration are pinned as ARGs in the Dockerfile.
EXTRA_BUILD_ARGS=""
#=============================================================================

SCRIPT_DIR="$(dirname "$(realpath "$0")")"
REPO_ROOT="$(dirname "${SCRIPT_DIR}")"
# Directory with the Dockerfile, also the build context.
IMAGE_DIR="${REPO_ROOT}/kosit"
export IMAGE_DIR IMAGE_NAME IMAGE_TAG REGISTRY OWNER EXTRA_BUILD_ARGS

exec "${SCRIPT_DIR}/build-container-multiarch.sh" "$@"

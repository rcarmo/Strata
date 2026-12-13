#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$repo/scripts/project-tmp.sh"
export PROJECT_TMP_ROOT="$(project_tmp_resolve strata)"
project_tmp_init "$PROJECT_TMP_ROOT"
purpose="${STRATA_QWEN4_PURPOSE:-qwen4-20261204}"
[[ "$purpose" =~ ^qwen4-[a-z0-9-]+$ ]] || { echo 'Invalid Qwen4 purpose' >&2; exit 2; }
export STRATA_QWEN4_RUN="$PROJECT_TMP_ROOT/runs/$purpose" STRATA_BUILD_ROOT="$PROJECT_TMP_ROOT/build/$purpose"
mkdir -p "$STRATA_QWEN4_RUN/"{tmp,tests,logs,packages} "$STRATA_BUILD_ROOT" "$PROJECT_TMP_ROOT/cache/"{cuda,python,xdg,pip,uv,bun,npm,huggingface}
export TMPDIR="$STRATA_QWEN4_RUN/tmp" TMP="$STRATA_QWEN4_RUN/tmp" TEMP="$STRATA_QWEN4_RUN/tmp" STRATA_TEST_TMPDIR="$STRATA_QWEN4_RUN/tests"
export CUDA_CACHE_PATH="$PROJECT_TMP_ROOT/cache/cuda" PYTHONPYCACHEPREFIX="$PROJECT_TMP_ROOT/cache/python" PYTHONDONTWRITEBYTECODE=1
export XDG_CACHE_HOME="$PROJECT_TMP_ROOT/cache/xdg" PIP_CACHE_DIR="$PROJECT_TMP_ROOT/cache/pip" UV_CACHE_DIR="$PROJECT_TMP_ROOT/cache/uv"
export BUN_INSTALL_CACHE_DIR="$PROJECT_TMP_ROOT/cache/bun" npm_config_cache="$PROJECT_TMP_ROOT/cache/npm" HF_HOME="$PROJECT_TMP_ROOT/cache/huggingface"
export STRATA_NVCC="${STRATA_NVCC:-$(command -v nvcc || printf %s /usr/local/cuda/bin/nvcc)}"
cd "$repo"
exec "$@"

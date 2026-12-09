#!/bin/bash
set -euo pipefail
umask 077
root=/home/agent/.local/lib/strata/qwen4-service-0.1.77
state=/home/agent/.local/state/strata-qwen4
cache=/home/agent/.cache/strata/qwen4
scratch="${XDG_RUNTIME_DIR:?}/strata/qwen4"
mkdir -p "$state/conversation-spill-ud-iq4-xs" "$cache/cuda" "$scratch/tmp"
export STRATA_DATA_DIR="$state/data" CUDA_CACHE_PATH="$cache/cuda" XDG_CACHE_HOME="$cache"
export TMPDIR="$scratch/tmp" TMP="$scratch/tmp" TEMP="$scratch/tmp"
unset PYTHONHOME LD_PRELOAD LD_LIBRARY_PATH
export PYTHONPATH="$root/terminal" PYTHONNOUSERSITE=1
# parallel: 2 (two sessions): a long prompt read gives way to a shorter waiting request without the default cap of 2 (#656)
export STRATA_YIELDS_MAX=64
/usr/bin/nvidia-smi --query-gpu=power.limit --format=csv,noheader,nounits | /usr/bin/awk 'NF { n++; if ($1 != 100) bad=1 } END { exit(n != 1 || bad) }'
exec "$root/python/bin/python" -Bs "$root/terminal/serve/server.py" --engine strata --config /home/agent/.config/strata/qwen4.json --host 192.168.1.208 --port 8112 --no-api-key --offline --strict-model

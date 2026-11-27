#!/usr/bin/env bash
# Serve an open model with vLLM's OpenAI-compatible server on the GPU host, for the
# agent-sociology `backend: openai` (harness/backend_openai.py). See README.md in this directory.
#
# Run this ON THE GPU HOST. The builder that wrote it never ran it: NOT VERIFIED against a real vLLM, and
# no install method for vLLM is assumed (see VLLM_CMD below).
#
# It will not start when
#   - a VR runtime process is running (the GPU belongs to VR then), or
#   - /tmp/gpu.lock is held (a sprint job, or another server, has the GPU).
# Both checks happen once, at start. Nothing here stops the server when VR starts later: stop it
# yourself before the 20:00-23:00 VR window.
#
# usage: vllm-serve.sh [-m MODEL] [-p PORT] [-g GPU_FRACTION] [-H HOST] [-l MAX_MODEL_LEN]
#                      [-n] [-- extra vllm serve args...]
#   -m  model id (default $VLLM_MODEL or Qwen/Qwen3-8B)
#   -p  port (default 8000)
#   -g  --gpu-memory-utilization (default 0.85; lower it if the desktop/VR needs VRAM)
#   -H  address to bind (default: the GPU host's LAN address, from the default route; never 0.0.0.0)
#   -l  --max-model-len (default: the model's own; one 30k-character tool output is 8-10k tokens,
#       so use >= 32768 for agents that run commands)
#   -n  dry run: do the checks and the lock, print the command, do not start vLLM
#
# environment:
#   GPU_LOCK  lock file shared with other GPU jobs (default /tmp/gpu.lock)
#   VLLM_CMD  how to run vLLM, split on spaces, e.g. `vllm` (default if it is on PATH) or
#             `uvx vllm` or a path to a venv's bin/vllm. TODO(operator): verify what works on the GPU host.
#   VLLM_API_KEY  if set, vLLM requires it as a Bearer token (TODO(operator): confirm your vLLM
#             version reads it from the environment); then set `api_key_env: VLLM_API_KEY` in the
#             harness config on the client.

set -euo pipefail

LOCK="${GPU_LOCK:-/tmp/gpu.lock}"
VR_PATTERN='monado-service|wivrn-server|vrserver|vrcompositor|vrmonitor'

MODEL="${VLLM_MODEL:-Qwen/Qwen3-8B}"
PORT=8000
GPU_UTIL=0.85
HOST=""
MAX_LEN=""
DRY_RUN=0
extra=()

usage() { sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    -m | --model) MODEL="${2:?missing value for $1}"; shift 2 ;;
    -p | --port) PORT="${2:?missing value for $1}"; shift 2 ;;
    -g | --gpu-memory-utilization) GPU_UTIL="${2:?missing value for $1}"; shift 2 ;;
    -H | --host) HOST="${2:?missing value for $1}"; shift 2 ;;
    -l | --max-model-len) MAX_LEN="${2:?missing value for $1}"; shift 2 ;;
    -n | --dry-run) DRY_RUN=1; shift ;;
    -h | --help) usage; exit 0 ;;
    --) shift; extra=("$@"); break ;;
    *) echo "vllm-serve: unknown argument: $1" >&2; usage >&2; exit 64 ;;
  esac
done

case "$PORT" in
  '' | *[!0-9]*) echo "vllm-serve: port must be a number, got '$PORT'" >&2; exit 64 ;;
esac
if ! [[ "$GPU_UTIL" =~ ^(0?\.[0-9]+|1(\.0+)?)$ ]]; then
  echo "vllm-serve: --gpu-memory-utilization must be a fraction like 0.85, got '$GPU_UTIL'" >&2
  exit 64
fi

for tool in pgrep flock; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "vllm-serve: $tool is required for the safety checks and is not installed" >&2
    exit 69
  fi
done

# 1. never start while the VR stack is up (pgrep: 0 = found, 1 = none, anything else = broken)
rc=0
vr="$(pgrep -af "$VR_PATTERN")" || rc=$?
if [ "$rc" -eq 0 ]; then
  echo "vllm-serve: refusing to start, a VR runtime is running (the GPU is VR's now):" >&2
  echo "$vr" >&2
  exit 75
elif [ "$rc" -ne 1 ]; then
  echo "vllm-serve: pgrep failed (exit $rc); cannot tell whether VR is running" >&2
  exit 69
fi

# 2. the GPU lock: held for as long as vLLM (and its workers, which inherit fd 9) lives
exec 9>>"$LOCK"
if ! flock -n 9; then
  echo "vllm-serve: $LOCK is held (a sprint job or another server has the GPU); not starting." >&2
  echo "vllm-serve: see who: fuser -v $LOCK" >&2
  exit 75
fi

# 3. which vLLM
if [ -z "${VLLM_CMD:-}" ]; then
  if command -v vllm >/dev/null 2>&1; then
    VLLM_CMD=vllm
  else
    echo "vllm-serve: vLLM is not on PATH and VLLM_CMD is not set." >&2
    echo "vllm-serve: provide it, e.g. VLLM_CMD='uvx vllm' (not tested; see README.md)." >&2
    exit 69
  fi
fi
read -r -a cmd <<<"$VLLM_CMD"

# 4. bind the LAN address, not every interface
if [ -z "$HOST" ]; then
  # `|| true`: under `set -e -o pipefail` a failing `ip` would exit here, silently, before the
  # message below; an empty HOST is what the check handles.
  HOST="$(ip -4 route get 1.1.1.1 2>/dev/null |
    awk '{for (i = 1; i < NF; i++) if ($i == "src") { print $(i + 1); exit }}')" || true
  if [ -z "$HOST" ]; then
    echo "vllm-serve: cannot work out the LAN address; pass -H <address>" >&2
    exit 64
  fi
fi

cmd+=(serve "$MODEL" --host "$HOST" --port "$PORT" --gpu-memory-utilization "$GPU_UTIL"
  --enable-auto-tool-choice --tool-call-parser hermes)
if [ -n "$MAX_LEN" ]; then
  cmd+=(--max-model-len "$MAX_LEN")
fi
cmd+=("${extra[@]+"${extra[@]}"}")

echo "vllm-serve: serving $MODEL on http://$HOST:$PORT/v1 (GPU lock held on $LOCK)" >&2
printf 'vllm-serve: command:' >&2
printf ' %q' "${cmd[@]}" >&2
printf '\n' >&2
if [ "$DRY_RUN" = 1 ]; then
  echo "vllm-serve: dry run, not starting vLLM" >&2
  exit 0
fi
exec "${cmd[@]}"

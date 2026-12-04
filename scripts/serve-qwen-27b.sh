#!/bin/bash
# Launcher for vLLM, called by llama-swap.
# llama-swap allocates a port and passes it as $1.
# Uses the shared, pinned vLLM container runtime.
set -e

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKSPACE="$(dirname "$REPO_ROOT")"

PORT="${1:?port arg required}"

# OrcaRouter's uncensored Qwen3.8-27B FP8 checkpoint on the primary GPU. Load
# the immutable local snapshot rather than resolving a mutable Hub ref at
# process start. The public served-model name intentionally remains unchanged
# so front ends and API clients do not need reconfiguration. The model natively
# supports 262K, but this single-user profile caps it at 128K to preserve VRAM
# headroom for the persistent image worker. Use the checkpoint's bundled chat
# template so reasoning_effort and preserve_thinking remain available.
MODEL_REVISION="0f3cdb83820a8190ffedaef5b29cf4a635e49b4d"
MODEL_SNAPSHOT="$WORKSPACE/models/hf/hub/models--orcarouter--Qwen3.8-27B-Uncensored-FP8/snapshots/$MODEL_REVISION"

exec bash "$REPO_ROOT/scripts/run-vllm.sh" "$PORT" "${PRIMARY_GPU:-0}" "$MODEL_SNAPSHOT" \
  --trust-remote-code \
  --served-model-name qwen3.8-27B-FP8 \
  --port "$PORT" \
  --host 127.0.0.2 \
  --max-model-len 131072 \
  --max-num-seqs 2 \
  --gpu-memory-utilization 0.45 \
  --reasoning-parser qwen3 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_coder

#!/bin/bash
# Launcher for vLLM (Qwen2.5-Coder-7B base), called by llama-swap.
# FIM/autocomplete backend for VS Code tab-complete on the primary GPU.
set -e

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKSPACE="$(dirname "$REPO_ROOT")"

PORT="${1:?port arg required}"

# Use the completion checkpoint with raw FIM prompts, not chat messages.
# Reserve 1 GiB of KV cache explicitly: enough for two 8K sequences. Automatic
# memory profiling can miscount allocations from other resident GPU workers.
MODEL_REVISION="0396a76181e127dfc13e5c5ec48a8cee09938b02"
MODEL_SNAPSHOT="$WORKSPACE/models/hf/hub/models--Qwen--Qwen2.5-Coder-7B/snapshots/$MODEL_REVISION"

exec bash "$REPO_ROOT/scripts/run-vllm.sh" "$PORT" "${PRIMARY_GPU:-0}" "$MODEL_SNAPSHOT" \
  --trust-remote-code \
  --served-model-name qwen-coder-7B \
  --port "$PORT" \
  --host 127.0.0.2 \
  --max-model-len 8192 \
  --max-num-seqs 2 \
  --gpu-memory-utilization 0.17 \
  --kv-cache-memory-bytes 1073741824 \
  --dtype bfloat16

#!/bin/bash
# Qwen4's release-specific vLLM runtime, managed by llama-swap.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKSPACE="$(dirname "$REPO_ROOT")"
PORT="${1:?port arg required}"

# Weights and the shared vLLM runtime are pinned independently.
MODEL_REVISION="4d35041fcd017a5608bd83bb65388757919d029c"
MODEL_SNAPSHOT="models--Qwen--Qwen4-35B-A3B-FP8/snapshots/$MODEL_REVISION"
if [[ ! -f "$WORKSPACE/models/hf/hub/$MODEL_SNAPSHOT/config.json" ]]; then
  echo "Download Qwen/Qwen4-35B-A3B-FP8 revision $MODEL_REVISION first; see docs/models.md." >&2
  exit 1
fi

# The FP8 n-gram table stays on the primary GPU. Budget includes its ~20.5 GB,
# the ~39.7 GB model, KV cache, and overhead alongside the persistent workers.
# Fix the KV budget: WSL profiling counts other resident workers as overhead.
# Keep the existing 256K context profile and native Qwen4 tokenizer/parsers.
exec bash "$REPO_ROOT/scripts/run-vllm.sh" "$PORT" "${PRIMARY_GPU:-0}" "$WORKSPACE/models/hf/hub/$MODEL_SNAPSHOT" \
  --trust-remote-code \
  --served-model-name qwen4-35B-A3B-FP8 \
  --port "$PORT" \
  --host 127.0.0.2 \
  --max-model-len 262144 \
  --max-num-seqs 2 \
  --gpu-memory-utilization 0.72 \
  --kv-cache-memory-bytes 8589934592 \
  --engram-config '{"cpu_offload":false}' \
  --kv-cache-dtype nvfp4 \
  --attention-config.indexer_kv_dtype fp8 \
  --enable-prefix-caching \
  --disable-flashinfer-autotune \
  --reasoning-parser qwen4 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen4 \
  --speculative-config '{"method":"mtp","num_speculative_tokens":3,"index_share_for_mtp_iteration":true}'

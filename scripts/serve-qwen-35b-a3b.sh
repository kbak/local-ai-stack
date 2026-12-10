#!/bin/bash
# Qwen4's release-specific vLLM runtime, managed by llama-swap.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKSPACE="$(dirname "$REPO_ROOT")"
PORT="${1:?port arg required}"

# DealignAI's uncensored Qwen4-35B-A3B NVFP4 checkpoint on the primary GPU.
# Weights and the shared vLLM runtime are pinned independently. The served model
# name intentionally stays qwen4-35B-A3B-NVFP4 so clients need no reconfiguration.
MODEL_REVISION="d5c7e9e04dd78be803bea6836f82159aa1dc822e"
MODEL_SNAPSHOT="models--dealignai--Qwen4-35B-A3B-UNCENSORED-NVFP4/snapshots/$MODEL_REVISION"
if [[ ! -f "$WORKSPACE/models/hf/hub/$MODEL_SNAPSHOT/config.json" ]]; then
  echo "Download dealignai/Qwen4-35B-A3B-UNCENSORED-NVFP4 revision $MODEL_REVISION first; see docs/models.md." >&2
  exit 1
fi

# The FP8 n-gram table stays on the primary GPU. Budget includes its ~20.5 GB,
# ~26.4 GB of other weights, KV cache, and runtime overhead.
# Fix the KV budget: WSL profiling counts other resident workers as overhead.
# Keep the existing 256K context profile and native Qwen4 tokenizer/parsers.
exec bash "$REPO_ROOT/scripts/run-vllm.sh" "$PORT" "${PRIMARY_GPU:-0}" "$WORKSPACE/models/hf/hub/$MODEL_SNAPSHOT" \
  --trust-remote-code \
  --quantization modelopt_mixed \
  --served-model-name qwen4-35B-A3B-NVFP4 \
  --port "$PORT" \
  --host 127.0.0.2 \
  --max-model-len 262144 \
  --max-num-seqs 2 \
  --gpu-memory-utilization 0.65 \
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

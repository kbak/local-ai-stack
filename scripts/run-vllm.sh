#!/bin/bash
# Shared, immutable vLLM runtime. Usage: run-vllm.sh PORT GPU MODEL [serve args...]
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKSPACE="$(dirname "$REPO_ROOT")"
PORT="${1:?port arg required}"
GPU="${2:?GPU arg required}"
shift 2

RUNTIME_IMAGE="vllm/vllm-openai@sha256:5db74326d369be645e368454e81e0fd46e5bc0b383996254838bd776ebcd88ae"
CACHE="$WORKSPACE/models/vllm-runtime-cache"
mkdir -p "$CACHE"

# Preserve physical GPU indices on WSL; CUDA_VISIBLE_DEVICES selects the worker.
# Read-only weights, writable compiled kernels, and local-only worker sockets.
exec docker run --rm --init --pull never \
  --name "local-ai-vllm-$PORT" \
  --user "$(id -u):$(id -g)" \
  --gpus all --env "CUDA_VISIBLE_DEVICES=$GPU" \
  --network host --shm-size 1g \
  --env HOME=/tmp \
  --env HF_HOME=/cache/hf \
  --env "HF_HUB_CACHE=$WORKSPACE/models/hf/hub" \
  --env HF_HUB_OFFLINE=1 \
  --env VLLM_CACHE_ROOT=/cache/vllm \
  --env TRITON_CACHE_DIR=/cache/triton \
  --env FLASHINFER_WORKSPACE_BASE=/cache \
  --env TORCHINDUCTOR_CACHE_DIR=/cache/torchinductor \
  --env TORCHINDUCTOR_COMPILE_THREADS=16 \
  --env CUDA_DEVICE_ORDER=PCI_BUS_ID \
  --env VLLM_HOST_IP=127.0.0.1 \
  --volume "$WORKSPACE/models/hf/hub:$WORKSPACE/models/hf/hub:ro" \
  --volume "$CACHE:/cache" \
  "$RUNTIME_IMAGE" "$@"

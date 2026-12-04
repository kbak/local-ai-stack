#!/usr/bin/env bash
# Bootstrap AI-side services on this machine.
# - native llama-swap (port 8080)
# - docker-compose.ai.yml (audio-api)
# Waits for all audio models to finish warming before exiting.
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE="$(dirname "$SCRIPT_DIR")"

# Export .env so llama-swap and its serve-*.sh subprocesses inherit all vars
# (SECONDARY_GPU in particular — serve-reranker.sh reads it directly).
# docker-compose reads .env on its own; llama-swap only sees what we export.
set -a
. "$SCRIPT_DIR/.env"
set +a

cd "$SCRIPT_DIR"
echo "Starting llama-swap..."
# Docker clients forward SIGHUP; isolate the router's session as well as ignoring
# hangups so closing the launching terminal cannot stop resident containers.
nohup setsid llama-swap -listen '[::1]:8080' --config config/llama-swap.yaml </dev/null >/tmp/llama-swap.log 2>&1 &
disown

echo "Pre-loading qwen-coder-7B (cuda0_coder, persistent)..."
until curl -sf http://localhost:8080/v1/completions \
    -H "Content-Type: application/json" \
    -d '{"model":"qwen-coder-7B","prompt":"<|fim_prefix|>def add(a, b):\n    return <|fim_suffix|>\n<|fim_middle|>","max_tokens":1,"temperature":0}' \
    >/dev/null 2>&1; do
    sleep 2
done

echo "Pre-loading bge-reranker-v2-m3 (cuda1_reranker, persistent)..."
until curl -sf http://localhost:8080/v1/rerank \
    -H "Content-Type: application/json" \
    -d '{"model":"bge-reranker-v2-m3","query":"test","documents":["doc"]}' \
    >/dev/null 2>&1; do
    sleep 2
done

# Preserve the selected model when this script is run against an existing
# llama-swap instance. Requesting 35B while another cuda0_main member is active
# would make the group's swap policy evict it.
running_main_model="$(
    curl -sf http://localhost:8080/running \
        | jq -r '.running[]
            | select(.model == "qwen4-35B-A3B-FP8"
                  or .model == "qwen3.8-27B-FP8")
            | .model' \
        | head -n 1
)"

if [[ -n "$running_main_model" ]]; then
    echo "Keeping already-loaded main chat model: $running_main_model"
else
    echo "No main chat model is loaded; pre-loading 35B..."
    until curl -sf http://localhost:8080/v1/chat/completions \
        -H "Content-Type: application/json" \
        -d '{"model":"qwen4-35B-A3B-FP8","messages":[{"role":"user","content":"hi"}],"max_tokens":1}' \
        >/dev/null 2>&1; do
        sleep 2
    done
fi

# yt-dlp-service is managed separately by scripts/setup-ytdlp.sh on the server host.

echo "Waiting for dockerd socket..."
for i in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 1; done
if grep -qi microsoft /proc/version 2>/dev/null; then
    echo "Running wsl-host-forward..."
    sudo /usr/local/sbin/wsl-host-forward || echo "(wsl-host-forward failed; container->host routing may be degraded)"
fi

echo "Starting Docker services (ai)..."
compose=(docker compose -f "$SCRIPT_DIR/docker-compose.ai.yml")
image_pins="$SCRIPT_DIR/.local/releases/ai.json"
if [ -f "$image_pins" ]; then compose+=(-f "$image_pins"); fi
"${compose[@]}" up -d --wait

echo "Waiting for audio-api to load Whisper + Kokoro + voice cloning..."
until curl -sf --max-time 3 http://127.0.0.1:8088/health >/dev/null; do
    sleep 3
done

echo "Pre-loading qwen-image-2.1 (cuda0_image, persistent)..."
# Query the upstream model endpoint to load the weights without generating an image.
until curl -sf http://localhost:8080/upstream/qwen-image-2.1/v1/models \
    >/dev/null 2>&1; do
    sleep 2
done

echo "AI stack is up."

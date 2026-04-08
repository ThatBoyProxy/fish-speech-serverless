#!/bin/bash
set -euo pipefail

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >&2; }

# ============================================================
# Step 1: Verify network volume is mounted
# ============================================================
if [ ! -d "${MODEL_VOLUME_PATH}" ]; then
    log "ERROR: Network volume not mounted at ${MODEL_VOLUME_PATH}"
    log "Make sure you attached a network volume to the serverless endpoint."
    exit 1
fi

# Create voices directory on the volume if needed
mkdir -p "${VOICE_VOLUME_PATH}"

# ============================================================
# Step 2: Check model is present on the volume
# ============================================================
# We expect the model pre-loaded at /runpod-volume/s2-pro/
# (uploaded via a GPU pod beforehand to avoid cold-start download)
if [ ! -f "${MODEL_VOLUME_PATH}/s2-pro/config.json" ]; then
    log "Model not found at ${MODEL_VOLUME_PATH}/s2-pro/"
    log "Attempting download from HuggingFace (fishaudio/s2-pro)..."
    log "WARNING: This will be slow on first cold start (~11GB download)"
    python3 -c "
from huggingface_hub import snapshot_download
import os
model_path = os.environ['MODEL_VOLUME_PATH'] + '/s2-pro'
os.makedirs(model_path, exist_ok=True)
snapshot_download(
    repo_id='fishaudio/s2-pro',
    local_dir=model_path,
    repo_type='model',
)
print('Model download complete.')
"
    log "Model download complete"
else
    log "Model found at ${MODEL_VOLUME_PATH}/s2-pro/"
fi

# ============================================================
# Step 3: Set up symlinks so Fish Speech finds everything
# ============================================================
# The Fish Speech image expects models at /app/checkpoints/s2-pro/
# and references at /app/references/

# Checkpoints symlink
if [ -L "/app/checkpoints" ]; then
    rm /app/checkpoints
fi
if [ -d "/app/checkpoints" ]; then
    rm -rf /app/checkpoints
fi
ln -sf "${MODEL_VOLUME_PATH}" /app/checkpoints
log "Linked /app/checkpoints -> ${MODEL_VOLUME_PATH}"

# References symlink
if [ -L "/app/references" ]; then
    rm /app/references
fi
if [ -d "/app/references" ]; then
    cp -r /app/references/* "${VOICE_VOLUME_PATH}/" 2>/dev/null || true
    rm -rf /app/references
fi
ln -sf "${VOICE_VOLUME_PATH}" /app/references
log "Linked /app/references -> ${VOICE_VOLUME_PATH}"

# ============================================================
# Step 4: Start Fish Speech API server in background
# ============================================================
log "Starting Fish Speech API server on 127.0.0.1:8080..."
cd /app

# Launch the server using the image's built-in entrypoint
/app/start_server.sh &
FISH_PID=$!

# Wait for it to become healthy
log "Waiting for Fish Speech server to be ready..."
MAX_RETRIES=300  # 5 minutes for model loading
RETRY=0
until curl -sf http://127.0.0.1:8080/v1/health > /dev/null 2>&1; do
    RETRY=$((RETRY+1))
    if ! kill -0 $FISH_PID 2>/dev/null; then
        log "ERROR: Fish Speech server process died"
        exit 1
    fi
    if [ $RETRY -ge $MAX_RETRIES ]; then
        log "ERROR: Fish Speech server failed to start within ${MAX_RETRIES}s"
        kill $FISH_PID 2>/dev/null || true
        exit 1
    fi
    if [ $((RETRY % 15)) -eq 0 ]; then
        log "Still waiting... ($RETRY/${MAX_RETRIES}s)"
    fi
    sleep 1
done
log "Fish Speech API server is healthy! (${RETRY}s startup time)"

# ============================================================
# Step 5: Start the RunPod serverless handler
# ============================================================
log "Starting RunPod serverless handler..."
exec /app/.venv/bin/python /app/handler.py

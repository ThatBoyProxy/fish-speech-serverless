FROM fishaudio/fish-speech:server-cuda

USER root

# Install runpod + requests into the uv-managed venv
# The base image has a .venv at /app/.venv created by uv sync
RUN uv pip install --python /app/.venv/bin/python runpod requests

# Copy our handler and startup script
COPY handler.py /app/handler.py
COPY start.sh /app/start_serverless.sh
RUN chmod +x /app/start_serverless.sh

# Environment for Fish Speech server
ENV LLAMA_CHECKPOINT_PATH="checkpoints/s2-pro"
ENV DECODER_CHECKPOINT_PATH="checkpoints/s2-pro/codec.pth"
ENV DECODER_CONFIG_NAME="modded_dac_vq"
ENV API_SERVER_NAME="127.0.0.1"
ENV API_SERVER_PORT="8080"

# RunPod mounts the network volume at /runpod-volume
# Model lives at /runpod-volume/s2-pro/
# Voice references live at /runpod-volume/voices/
ENV MODEL_VOLUME_PATH="/runpod-volume"
ENV VOICE_VOLUME_PATH="/runpod-volume/voices"

# RunPod workers run as root, so no USER switch needed
ENTRYPOINT ["/app/start_serverless.sh"]

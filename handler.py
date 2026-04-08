"""
RunPod Serverless Handler for Fish Speech S2-Pro TTS

Actions:
  - tts: Generate speech from text using a cloned voice or inline reference
  - clone_voice: Add a voice reference (audio + transcript) for reuse
  - list_voices: List all available cloned voice IDs
  - delete_voice: Delete a cloned voice reference

The Fish Speech API server runs on 127.0.0.1:8080 (started by start.sh).
This handler proxies requests to it.
"""

import base64
import json
import os
import tempfile

import requests
import runpod

FISH_URL = os.environ.get("FISH_URL", "http://127.0.0.1:8080")


def tts_handler(input_data: dict) -> dict:
    """
    Generate speech from text.

    Required: text (str)
    Optional:
      - reference_id (str): Use a previously cloned voice ID
      - reference_audio (str): Base64-encoded audio for inline reference
      - reference_text (str): Transcript for inline reference audio
      - format (str): "wav" (default), "mp3", "opus", "pcm"
      - temperature (float): 0.1-1.0, default 0.8
      - top_p (float): 0.1-1.0, default 0.8
      - repetition_penalty (float): 0.9-2.0, default 1.1
      - chunk_length (int): 100-1000, default 200
      - seed (int): Random seed for reproducibility
    """
    text = input_data.get("text")
    if not text:
        return {"error": "Missing required field: text"}

    reference_id = input_data.get("reference_id")
    reference_audio_b64 = input_data.get("reference_audio")
    reference_text = input_data.get("reference_text", "")
    audio_format = input_data.get("format", "wav")
    temperature = input_data.get("temperature", 0.8)
    top_p = input_data.get("top_p", 0.8)
    repetition_penalty = input_data.get("repetition_penalty", 1.1)
    chunk_length = input_data.get("chunk_length", 200)
    seed = input_data.get("seed")

    # Build the TTS request payload matching ServeTTSRequest schema
    payload = {
        "text": text,
        "format": audio_format,
        "temperature": temperature,
        "top_p": top_p,
        "repetition_penalty": repetition_penalty,
        "chunk_length": chunk_length,
        "streaming": False,
        "normalize": True,
        "use_memory_cache": "off",
    }

    if seed is not None:
        payload["seed"] = seed

    # Use reference_id if provided (previously cloned voice via /v1/references/add)
    if reference_id:
        payload["reference_id"] = reference_id
        payload["use_memory_cache"] = "on"

    # Or use inline reference audio (base64 encoded)
    # ServeReferenceAudio has a model_validator that auto-decodes base64 strings
    elif reference_audio_b64:
        payload["references"] = [
            {
                "audio": reference_audio_b64,
                "text": reference_text,
            }
        ]

    # Make the request to the Fish Speech API
    # The /v1/tts endpoint returns raw audio bytes
    try:
        resp = requests.post(
            f"{FISH_URL}/v1/tts",
            json=payload,
            timeout=180,
        )

        if resp.status_code != 200:
            try:
                err = resp.json()
            except Exception:
                err = resp.text[:500]
            return {"error": f"TTS generation failed (HTTP {resp.status_code})", "details": err}

        # Return audio as base64
        audio_b64 = base64.b64encode(resp.content).decode("utf-8")
        content_types = {
            "wav": "audio/wav",
            "mp3": "audio/mpeg",
            "opus": "audio/ogg",
            "pcm": "application/octet-stream",
        }
        return {
            "audio": audio_b64,
            "format": audio_format,
            "content_type": content_types.get(audio_format, "application/octet-stream"),
            "size_bytes": len(resp.content),
        }

    except requests.exceptions.Timeout:
        return {"error": "TTS generation timed out (180s limit)"}
    except Exception as e:
        return {"error": f"TTS generation failed: {str(e)}"}


def clone_voice_handler(input_data: dict) -> dict:
    """
    Add a voice reference for reuse in TTS.

    Required:
      - id (str): Voice ID (alphanumeric, hyphens, underscores, spaces, max 255 chars)
      - audio (str): Base64-encoded audio file (wav recommended)
      - text (str): Transcript of the audio

    The reference is saved to /runpod-volume/voices/{id}/ which persists
    across serverless worker restarts via the network volume.
    """
    voice_id = input_data.get("id")
    audio_b64 = input_data.get("audio")
    text = input_data.get("text")

    if not voice_id:
        return {"error": "Missing required field: id"}
    if not audio_b64:
        return {"error": "Missing required field: audio (base64-encoded)"}
    if not text:
        return {"error": "Missing required field: text (transcript of the audio)"}

    # Decode the audio bytes
    try:
        audio_bytes = base64.b64decode(audio_b64)
    except Exception:
        return {"error": "Invalid base64 encoding for audio"}

    # Write to a temp file and POST as multipart form data
    # The /v1/references/add endpoint expects: id (string), audio (file), text (string)
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(audio_bytes)
            tmp_path = tmp.name

        with open(tmp_path, "rb") as f:
            resp = requests.post(
                f"{FISH_URL}/v1/references/add",
                files={"audio": (f"{voice_id}.wav", f, "audio/wav")},
                data={"id": voice_id, "text": text},
                timeout=60,
            )

        os.unlink(tmp_path)

        if resp.status_code in (200, 201):
            return {"success": True, "voice_id": voice_id, "message": f"Voice '{voice_id}' cloned successfully"}
        else:
            try:
                err = resp.json()
            except Exception:
                err = resp.text[:500]
            return {"error": f"Failed to clone voice (HTTP {resp.status_code})", "details": err}

    except Exception as e:
        return {"error": f"Voice cloning failed: {str(e)}"}


def list_voices_handler(input_data: dict) -> dict:
    """List all available cloned voice IDs."""
    try:
        resp = requests.get(
            f"{FISH_URL}/v1/references/list",
            headers={"Accept": "application/json"},
            timeout=10,
        )
        if resp.status_code == 200:
            # Response format: {"success": true, "reference_ids": [...], "message": "..."}
            result = resp.json()
            return {"voices": result.get("reference_ids", [])}
        else:
            return {"error": f"Failed to list voices (HTTP {resp.status_code})"}
    except Exception as e:
        return {"error": f"Failed to list voices: {str(e)}"}


def delete_voice_handler(input_data: dict) -> dict:
    """
    Delete a cloned voice reference.

    Required: reference_id (str)
    """
    reference_id = input_data.get("reference_id")
    if not reference_id:
        return {"error": "Missing required field: reference_id"}

    try:
        resp = requests.delete(
            f"{FISH_URL}/v1/references/delete",
            json={"reference_id": reference_id},
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        if resp.status_code == 200:
            return {"success": True, "message": f"Voice '{reference_id}' deleted"}
        else:
            try:
                err = resp.json()
            except Exception:
                err = resp.text[:500]
            return {"error": f"Failed to delete voice (HTTP {resp.status_code})", "details": err}
    except Exception as e:
        return {"error": f"Failed to delete voice: {str(e)}"}


# Route actions to handlers
ACTION_MAP = {
    "tts": tts_handler,
    "clone_voice": clone_voice_handler,
    "list_voices": list_voices_handler,
    "delete_voice": delete_voice_handler,
}


def handler(event):
    """
    RunPod serverless handler entry point.

    Expected input format:
    {
        "action": "tts" | "clone_voice" | "list_voices" | "delete_voice",
        ...action-specific params...
    }

    If no action is specified and "text" is present, defaults to "tts".
    """
    input_data = event.get("input", {})

    # Default action to tts if text is provided but no action
    action = input_data.get("action")
    if not action and "text" in input_data:
        action = "tts"

    if action not in ACTION_MAP:
        return {
            "error": f"Unknown action: {action}. Valid actions: {list(ACTION_MAP.keys())}",
            "hint": "If you want TTS, include 'text' field or set action='tts'",
        }

    return ACTION_MAP[action](input_data)


# Start the RunPod serverless worker
runpod.serverless.start({"handler": handler})
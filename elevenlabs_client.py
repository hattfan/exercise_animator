import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


API_BASE_URL = "https://api.elevenlabs.io"
DEFAULT_MODEL_ID = "eleven_multilingual_v2"


def _read_error(error):
    body = error.read()
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        detail = body.decode("utf-8", errors="replace").strip()
    else:
        detail = payload.get("detail", payload) if isinstance(payload, dict) else payload
        if isinstance(detail, dict):
            detail = detail.get("message", detail)
        detail = str(detail)
    if not detail:
        detail = error.reason or "No error details were returned."
    return RuntimeError(f"ElevenLabs API returned HTTP {error.code}: {detail}")


def _open(request, timeout):
    try:
        return urlopen(request, timeout=timeout)
    except HTTPError as error:
        raise _read_error(error) from error
    except URLError as error:
        raise RuntimeError(f"Could not reach ElevenLabs: {error.reason}") from error


def list_voices(api_key, timeout=30):
    request = Request(
        f"{API_BASE_URL}/v2/voices",
        headers={
            "Accept": "application/json",
            "xi-api-key": api_key,
        },
    )
    with _open(request, timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    voices = payload.get("voices") if isinstance(payload, dict) else None
    if not isinstance(voices, list):
        raise RuntimeError("ElevenLabs returned an invalid voice list.")
    return [
        {"name": voice["name"], "voice_id": voice["voice_id"]}
        for voice in voices
        if isinstance(voice, dict)
        and isinstance(voice.get("name"), str)
        and isinstance(voice.get("voice_id"), str)
    ]


def generate_speech(api_key, voice_id, text, output_path, timeout=120):
    request = Request(
        f"{API_BASE_URL}/v1/text-to-speech/{quote(voice_id, safe='')}",
        data=json.dumps({
            "text": text,
            "model_id": DEFAULT_MODEL_ID,
        }).encode("utf-8"),
        headers={
            "Accept": "audio/mpeg",
            "Content-Type": "application/json",
            "xi-api-key": api_key,
        },
        method="POST",
    )
    with _open(request, timeout) as response:
        audio = response.read()
    if not audio:
        raise RuntimeError("ElevenLabs returned an empty audio file.")
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(audio)
    return path

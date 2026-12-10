import json
import os
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from app_paths import get_application_directory


API_BASE_URL = "https://api.elevenlabs.io"
DEFAULT_MODEL_ID = "eleven_v4"
DEFAULT_VOICE_NAME = "Roger - Laid-Back, Casual, Resonant"
LANGUAGE_CODES = {"swedish": "sv", "english": "en"}
API_KEY_ENV_VAR = "ELEVENLABS_API_KEY"
API_KEY_ENV_VARS = (API_KEY_ENV_VAR, "ELEVEN_LABS_API_KEY")


def find_default_voice(voices):
    exact_match = next(
        (
            voice for voice in voices
            if voice.get("name", "").casefold() == DEFAULT_VOICE_NAME.casefold()
        ),
        None,
    )
    if exact_match is not None:
        return exact_match

    roger_matches = [
        voice for voice in voices
        if voice.get("name", "").casefold().startswith("roger")
    ]
    return roger_matches[0] if len(roger_matches) == 1 else None


def get_api_key(env_file=None):
    for env_var in API_KEY_ENV_VARS:
        api_key = os.environ.get(env_var, "").strip()
        if api_key:
            return api_key

    env_path = (
        Path(env_file)
        if env_file is not None
        else get_application_directory() / ".env"
    )
    try:
        lines = env_path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError) as error:
        raise RuntimeError(
            f"Could not read the ElevenLabs API key from {env_path}: {error}"
        ) from error

    dotenv_values = {}
    for line in lines:
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        if entry.startswith("export "):
            entry = entry[len("export "):].lstrip()
        name, separator, value = entry.partition("=")
        name = name.strip()
        if not separator or name not in API_KEY_ENV_VARS:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            dotenv_values[name] = value[1:-1].strip()
        else:
            dotenv_values[name] = value.split(" #", 1)[0].strip()
    for env_var in API_KEY_ENV_VARS:
        if dotenv_values.get(env_var):
            return dotenv_values[env_var]
    return ""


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


def generate_speech(
    api_key,
    voice_id,
    text,
    output_path,
    language,
    timeout=120,
    previous_text=None,
    next_text=None,
):
    language_code = LANGUAGE_CODES.get(language)
    if language_code is None:
        raise ValueError(f"Unsupported speech language: {language}")

    request_body = {
        "text": text,
        "model_id": DEFAULT_MODEL_ID,
        "language_code": language_code,
    }
    if previous_text:
        request_body["previous_text"] = previous_text
    if next_text:
        request_body["next_text"] = next_text

    request = Request(
        f"{API_BASE_URL}/v1/text-to-speech/{quote(voice_id, safe='')}",
        data=json.dumps(request_body).encode("utf-8"),
        headers={
            "Accept": "audio/mpeg",
            "Content-Type": "application/json",
            "xi-api-key": api_key,
        },
        method="POST",
    )
    with _open(request, timeout) as response:
        audio = response.read()
        response_headers = getattr(response, "headers", None)
        raw_character_cost = (
            response_headers.get("character-cost")
            if response_headers is not None
            else None
        )
    if not audio:
        raise RuntimeError("ElevenLabs returned an empty audio file.")
    try:
        character_cost = int(raw_character_cost)
    except (TypeError, ValueError):
        character_cost = None
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(audio)
    return path, character_cost


def generate_speech_with_pause(
    api_key,
    voice_id,
    exercise_name,
    narration,
    language,
    output_path,
    timeout=120,
):
    name = exercise_name.strip()
    text = narration.strip()
    if language not in ("swedish", "english"):
        raise ValueError(f"Unsupported speech language: {language}")
    speech_parts = (name, text)
    if not all(speech_parts):
        raise ValueError("An exercise name and narration text are required.")

    import numpy as np
    from moviepy import AudioFileClip, concatenate_audioclips
    from moviepy.audio.AudioClip import AudioClip

    with tempfile.TemporaryDirectory(prefix="exercise-voice-") as temporary_directory:
        audio_clips = []
        character_costs = []
        combined_clip = None
        try:
            for index, speech_text in enumerate(speech_parts):
                segment_path = Path(temporary_directory) / f"segment_{index}.mp3"
                context = (
                    {"next_text": text}
                    if index == 0
                    else {"previous_text": name}
                )
                _, character_cost = generate_speech(
                    api_key,
                    voice_id,
                    speech_text,
                    segment_path,
                    language,
                    timeout=timeout,
                    **context,
                )
                character_costs.append(character_cost)
                speech_clip = AudioFileClip(str(segment_path))
                audio_clips.append(speech_clip)
                if index == 0:
                    channels = speech_clip.nchannels

                    def silence_frame(time, channels=channels):
                        if np.isscalar(time):
                            return np.zeros(channels)
                        return np.zeros((len(time), channels))

                    audio_clips.append(
                        AudioClip(silence_frame, duration=1.0, fps=44100)
                    )

            combined_clip = concatenate_audioclips(audio_clips)
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            combined_clip.write_audiofile(
                str(path),
                fps=44100,
                codec="libmp3lame",
                logger=None,
            )
        finally:
            try:
                if combined_clip is not None:
                    combined_clip.close()
            finally:
                for audio_clip in audio_clips:
                    audio_clip.close()

    total_character_cost = (
        sum(character_costs)
        if all(cost is not None for cost in character_costs)
        else None
    )
    return path, total_character_cost

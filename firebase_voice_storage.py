import mimetypes
import os
import shutil
import tempfile
import uuid
from copy import deepcopy
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlparse
from urllib.request import Request, urlopen

from app_paths import get_user_data_directory


VOICE_AUDIO_FIELDS = (
    "voice_intro",
    "voice_audio_swedish",
    "voice_audio_english",
    "voice_audio",
)
VOICE_STORAGE_NAMES = {
    "voice_intro": "Intro-voice",
    "voice_audio_swedish": "SE-voice",
    "voice_audio_english": "EN-voice",
    "voice_audio": "voice",
}
_AUDIO_SUFFIXES = {".aac", ".flac", ".m4a", ".mp3", ".ogg", ".wav"}
_DOWNLOAD_HOSTS = {
    "firebasestorage.googleapis.com",
    "storage.googleapis.com",
}


def _validate_exercise_id(exercise_id):
    if not isinstance(exercise_id, str):
        raise ValueError("A valid Firestore exercise document ID is required.")
    exercise_id = exercise_id.strip()
    if not exercise_id or "/" in exercise_id or "\\" in exercise_id:
        raise ValueError("A valid Firestore exercise document ID is required.")
    return exercise_id


def _normalize_bucket_name(storage_bucket):
    bucket_name = str(storage_bucket).strip()
    if bucket_name.startswith("gs://"):
        bucket_name = bucket_name[5:]
    bucket_name = bucket_name.rstrip("/")
    if not bucket_name:
        raise ValueError("A Firebase Storage bucket name is required.")
    return bucket_name


def _resolve_local_audio_path(audio_path):
    path = Path(audio_path).expanduser()
    if path.is_absolute():
        return path
    data_directory = get_user_data_directory()
    candidate = data_directory / path
    if candidate.is_file():
        return candidate
    return path.resolve()


def _voice_exercise_folder_name(exercise_id, exercise_name):
    folder_name = ""
    if isinstance(exercise_name, str):
        folder_name = "".join(
            character
            if character not in "/\\" and ord(character) >= 32
            else "_"
            for character in exercise_name.strip()
        )
        folder_name = folder_name.strip()
    if not folder_name:
        folder_name = "".join(
            character if character.isalnum() or character in "-_" else "_"
            for character in exercise_id
        )
    return folder_name


def _voice_object_name(exercise_id, exercise_name, field, suffix=".mp3"):
    if field not in VOICE_STORAGE_NAMES:
        raise ValueError("The exercise contains an unsupported voice file field.")
    if suffix not in _AUDIO_SUFFIXES:
        raise ValueError("The voice file has an unsupported file extension.")
    folder_name = _voice_exercise_folder_name(exercise_id, exercise_name)
    return (
        f"Exercises/{folder_name}/"
        f"{folder_name} - {VOICE_STORAGE_NAMES[field]}{suffix}"
    )


def _legacy_voice_object_names(exercise_id, exercise_name, field):
    folder_name = _voice_exercise_folder_name(exercise_id, exercise_name)
    return {
        f"exercises/{exercise_id}/voices/{field}",
        f"Exercises/{folder_name}/{VOICE_STORAGE_NAMES[field]}",
    }


def upload_voice_files(
    exercise_id,
    exercise,
    app,
    storage_bucket,
    previous_urls=None,
    previous_content_types=None,
    fields=None,
    previous_exercise_name=None,
):
    exercise_id = _validate_exercise_id(exercise_id)
    if not isinstance(exercise, dict):
        raise ValueError("A valid exercise is required to upload voice files.")
    exercise_name = exercise.get("exercise_name", "")
    if not isinstance(exercise_name, str):
        raise ValueError("The exercise contains an invalid name for voice Storage.")
    previous_urls = previous_urls or exercise.get("voice_storage_urls", {})
    if not isinstance(previous_urls, dict):
        raise ValueError("The exercise contains invalid voice Storage metadata.")
    previous_content_types = (
        previous_content_types
        or exercise.get("voice_storage_content_types", {})
    )
    if not isinstance(previous_content_types, dict):
        raise ValueError("The exercise contains invalid voice Storage metadata.")

    if fields is None:
        fields_to_upload = [
            "voice_intro",
            "voice_audio_swedish",
            "voice_audio_english",
        ]
        if not exercise.get("voice_audio_swedish") and not exercise.get(
            "voice_audio_english"
        ):
            fields_to_upload.append("voice_audio")
    else:
        if not isinstance(fields, (tuple, list, set)):
            raise ValueError("A valid set of voice fields is required.")
        fields_to_upload = list(dict.fromkeys(fields))
        if any(field not in VOICE_AUDIO_FIELDS for field in fields_to_upload):
            raise ValueError("The exercise contains an unsupported voice file field.")

    audio_sources = {}
    for field in fields_to_upload:
        audio_path = exercise.get(field, "")
        if not isinstance(audio_path, str):
            raise ValueError(f"The exercise contains an invalid {field} path.")
        if audio_path.strip():
            path = _resolve_local_audio_path(audio_path.strip())
            audio_sources[field] = path if path.is_file() else None

    has_existing_urls = any(previous_urls.get(field) for field in VOICE_AUDIO_FIELDS)
    if not audio_sources and not has_existing_urls:
        return {}, {}

    bucket_name = _normalize_bucket_name(storage_bucket)
    try:
        from firebase_admin import storage
    except ImportError as error:
        raise RuntimeError(
            "Firebase voice uploads require firebase-admin. "
            "Install the project dependencies with: "
            "python -m pip install -r requirements.txt"
        ) from error

    urls = {}
    content_types = {}
    bucket = storage.bucket(app=app)
    if fields is not None:
        for field in VOICE_AUDIO_FIELDS:
            if field in fields_to_upload or field not in previous_urls:
                continue
            _validate_voice_download_url(
                previous_urls[field],
                exercise_id,
                bucket_name,
                field,
                previous_exercise_name or exercise_name,
            )
            urls[field] = previous_urls[field]
            content_types[field] = previous_content_types.get(
                field,
                "audio/mpeg",
            )

    for field in VOICE_AUDIO_FIELDS:
        if field not in fields_to_upload:
            continue
        path = audio_sources.get(field)
        if path is None:
            audio_path = exercise.get(field, "")
            if audio_path and field in previous_urls:
                previous_url = previous_urls[field]
                _validate_voice_download_url(
                    previous_url,
                    exercise_id,
                    bucket_name,
                    field,
                    exercise_name,
                    previous_exercise_name,
                )
                urls[field] = previous_url
                content_types[field] = previous_content_types.get(
                    field,
                    "audio/mpeg",
                )
            elif audio_path:
                raise FileNotFoundError(
                    f"The {field.replace('_', ' ')} file was not found:\n"
                    f"{_resolve_local_audio_path(audio_path)}"
                )
            continue
        suffix = path.suffix.lower()
        if suffix not in _AUDIO_SUFFIXES:
            raise ValueError(
                f"Unsupported voice file type for '{path.name}'. "
                "Choose an MP3, WAV, M4A, AAC, OGG, or FLAC file."
            )
        object_name = _voice_object_name(
            exercise_id,
            exercise_name,
            field,
            suffix,
        )
        token = str(uuid.uuid4())
        blob = bucket.blob(object_name)
        blob.metadata = {"firebaseStorageDownloadTokens": token}
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        blob.upload_from_filename(
            str(path),
            content_type=content_type,
        )
        urls[field] = (
            "https://firebasestorage.googleapis.com/v0/b/"
            f"{quote(bucket_name, safe='')}/o/{quote(object_name, safe='')}"
            f"?alt=media&token={token}"
        )
        content_types[field] = content_type
    return urls, content_types


def delete_unreferenced_voice_files(
    exercise_id,
    previous_urls,
    current_urls,
    app,
    storage_bucket,
    exercise_name=None,
    previous_exercise_name=None,
):
    exercise_id = _validate_exercise_id(exercise_id)
    if not isinstance(previous_urls, dict) or not isinstance(current_urls, dict):
        raise ValueError("The exercise contains invalid voice Storage metadata.")
    if not previous_urls:
        return
    bucket_name = _normalize_bucket_name(storage_bucket)
    try:
        from firebase_admin import storage
    except ImportError as error:
        raise RuntimeError(
            "Firebase voice cleanup requires firebase-admin. "
            "Install the project dependencies with: "
            "python -m pip install -r requirements.txt"
        ) from error

    bucket = storage.bucket(app=app)
    for field, previous_url in previous_urls.items():
        previous_object_name = _validate_voice_download_url(
            previous_url,
            exercise_id,
            bucket_name,
            field,
            exercise_name,
            previous_exercise_name,
        )
        current_url = current_urls.get(field)
        if current_url is not None:
            current_object_name = _validate_voice_download_url(
                current_url,
                exercise_id,
                bucket_name,
                field,
                exercise_name,
                previous_exercise_name,
            )
            if current_object_name == previous_object_name:
                continue
        blob = bucket.blob(previous_object_name)
        if blob.exists():
            blob.delete()


def _validate_voice_download_url(
    download_url,
    exercise_id,
    bucket_name,
    field,
    exercise_name=None,
    previous_exercise_name=None,
):
    if field not in VOICE_AUDIO_FIELDS:
        raise ValueError("The exercise contains an unsupported voice file field.")
    if not isinstance(download_url, str):
        raise ValueError(f"The exercise contains an invalid {field} download URL.")

    parsed_url = urlparse(download_url)
    bucket_path = f"/v0/b/{quote(bucket_name, safe='')}/o/"
    query = parse_qs(parsed_url.query)
    if (
        parsed_url.scheme != "https"
        or parsed_url.hostname != "firebasestorage.googleapis.com"
        or parsed_url.username is not None
        or parsed_url.password is not None
        or parsed_url.port not in (None, 443)
        or parsed_url.fragment
        or not parsed_url.path.startswith(bucket_path)
        or not query.get("token")
    ):
        raise ValueError(f"The {field.replace('_', ' ')} URL is not trusted.")

    object_name = unquote(parsed_url.path[len(bucket_path):])
    accepted_object_names = set()
    exercise_names = [exercise_name]
    if previous_exercise_name:
        exercise_names.append(previous_exercise_name)
    for name in exercise_names:
        accepted_object_names.update(
            _legacy_voice_object_names(exercise_id, name, field)
        )
        accepted_object_names.update(
            _voice_object_name(exercise_id, name, field, suffix)
            for suffix in _AUDIO_SUFFIXES
        )
    if object_name not in accepted_object_names:
        raise ValueError(f"The {field.replace('_', ' ')} URL is not trusted.")
    return object_name


def is_valid_voice_download_url(
    download_url,
    exercise_id,
    storage_bucket,
    field,
    exercise_name=None,
):
    try:
        _validate_voice_download_url(
            download_url,
            _validate_exercise_id(exercise_id),
            _normalize_bucket_name(storage_bucket),
            field,
            exercise_name,
        )
    except (TypeError, ValueError):
        return False
    return True


def download_voice_files(
    exercise,
    download_directory,
    storage_bucket,
    timeout=30,
):
    if not isinstance(exercise, dict):
        raise ValueError("A valid exercise is required to download voice files.")
    exercise_id = _validate_exercise_id(
        exercise.get("firestore_exercise_id")
    )
    exercise_name = exercise.get("exercise_name", "")
    if not isinstance(exercise_name, str):
        raise ValueError("The exercise contains an invalid name for voice Storage.")
    bucket_name = _normalize_bucket_name(storage_bucket)
    voice_urls = exercise.get("voice_storage_urls", {})
    if not isinstance(voice_urls, dict):
        raise ValueError("The exercise contains invalid voice Storage metadata.")
    if any(field not in VOICE_AUDIO_FIELDS for field in voice_urls):
        raise ValueError("The exercise contains an unsupported voice Storage field.")
    content_types = exercise.get("voice_storage_content_types", {})
    if not isinstance(content_types, dict):
        raise ValueError("The exercise contains invalid voice Storage metadata.")

    downloaded_exercise = deepcopy(exercise)
    directory = Path(download_directory)
    directory.mkdir(parents=True, exist_ok=True)
    safe_id = "".join(
        character if character.isalnum() or character in "-_" else "_"
        for character in exercise_id
    )
    for field, download_url in voice_urls.items():
        _validate_voice_download_url(
            download_url,
            exercise_id,
            bucket_name,
            field,
            exercise_name,
        )
        content_type = content_types.get(field, "audio/mpeg")
        if not isinstance(content_type, str) or not (
            content_type.startswith("audio/")
            or content_type == "application/octet-stream"
        ):
            raise ValueError(f"The {field.replace('_', ' ')} content type is invalid.")
        suffix = _audio_suffix(content_type)
        destination = directory / f"firebase_{safe_id}_{field}{suffix}"
        marker_path = destination.with_suffix(destination.suffix + ".url")
        cached_url = ""
        if marker_path.is_file():
            cached_url = marker_path.read_text(encoding="utf-8")
        if (
            not destination.is_file()
            or destination.stat().st_size == 0
            or cached_url != download_url
        ):
            request = Request(
                download_url,
                headers={"User-Agent": "ExerciseAnimator"},
            )
            temporary_path = None
            marker_temporary_path = None
            try:
                with urlopen(request, timeout=timeout) as response:
                    final_url = urlparse(response.geturl())
                    if (
                        final_url.scheme != "https"
                        or final_url.hostname not in _DOWNLOAD_HOSTS
                        or final_url.username is not None
                        or final_url.password is not None
                    ):
                        raise ValueError(
                            "Firebase returned an untrusted voice download URL."
                        )
                    content_type = response.headers.get("Content-Type", "")
                    if content_type and not (
                        content_type.startswith("audio/")
                        or content_type == "application/octet-stream"
                    ):
                        raise ValueError(
                            f"Firebase returned an unexpected file type for {field}."
                        )
                    content_length = response.headers.get("Content-Length")
                    expected_size = int(content_length) if content_length else None
                    suffix = _audio_suffix(content_type or "audio/mpeg")
                    destination = directory / f"firebase_{safe_id}_{field}{suffix}"
                    marker_path = destination.with_suffix(
                        destination.suffix + ".url"
                    )
                    descriptor, temporary_name = tempfile.mkstemp(
                        prefix=f".{destination.name}.",
                        suffix=".part",
                        dir=directory,
                    )
                    temporary_path = Path(temporary_name)
                    downloaded = 0
                    with os.fdopen(descriptor, "wb") as audio_file:
                        while True:
                            chunk = response.read(64 * 1024)
                            if not chunk:
                                break
                            audio_file.write(chunk)
                            downloaded += len(chunk)
                    if downloaded == 0 or (
                        expected_size is not None and downloaded != expected_size
                    ):
                        raise RuntimeError(
                            f"The downloaded {field.replace('_', ' ')} file is incomplete."
                        )
                os.replace(temporary_path, destination)
                temporary_path = None
                descriptor, marker_temporary_name = tempfile.mkstemp(
                    prefix=f".{marker_path.name}.",
                    suffix=".part",
                    dir=directory,
                )
                marker_temporary_path = Path(marker_temporary_name)
                with os.fdopen(descriptor, "w", encoding="utf-8") as marker_file:
                    marker_file.write(download_url)
                os.replace(marker_temporary_path, marker_path)
                marker_temporary_path = None
                for old_path in directory.glob(f"firebase_{safe_id}_{field}.*"):
                    if old_path not in (destination, marker_path):
                        old_path.unlink()
            except (HTTPError, URLError, OSError) as error:
                raise RuntimeError(
                    f"Could not download {field.replace('_', ' ')} from Firebase: "
                    f"{error}"
                ) from error
            finally:
                if temporary_path is not None:
                    temporary_path.unlink(missing_ok=True)
                if marker_temporary_path is not None:
                    marker_temporary_path.unlink(missing_ok=True)
        downloaded_exercise[field] = str(destination.resolve())
    return downloaded_exercise


def _audio_suffix(content_type):
    mime_type = content_type.split(";", 1)[0].strip().lower()
    if mime_type in {"audio/mpeg", "audio/mp3"}:
        return ".mp3"
    suffix = mimetypes.guess_extension(mime_type) or ".mp3"
    if suffix == ".oga":
        suffix = ".ogg"
    if suffix not in _AUDIO_SUFFIXES:
        return ".mp3"
    return suffix

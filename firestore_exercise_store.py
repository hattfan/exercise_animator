import os
from copy import deepcopy
from pathlib import Path

from firebase_admin import firestore

from firebase_client import (
    EXERCISE_COLLECTION_NAME,
    get_firebase_app,
)
from firebase_voice_storage import (
    delete_unreferenced_voice_files,
    upload_voice_files,
)


COLLECTION_NAME = EXERCISE_COLLECTION_NAME


def _validate_document_id(document_id):
    if not isinstance(document_id, str):
        raise ValueError("A valid Firestore exercise document ID is required.")
    document_id = document_id.strip()
    if not document_id or "/" in document_id or "\\" in document_id:
        raise ValueError("A valid Firestore exercise document ID is required.")
    return document_id


def _collection(
    service_account_path,
    storage_bucket,
    collection_name=EXERCISE_COLLECTION_NAME,
):
    _firebase_admin, app = get_firebase_app(service_account_path, storage_bucket)
    return firestore.client(app=app).collection(collection_name)


def save_exercise(
    exercise,
    service_account_path,
    storage_bucket,
    collection_name=COLLECTION_NAME,
    return_saved_exercise=False,
):
    if not isinstance(exercise, dict) or exercise.get("format") != "floorball-exercise":
        raise ValueError("A valid floorball exercise is required.")

    data = deepcopy(exercise)
    _firebase_admin, app = get_firebase_app(service_account_path, storage_bucket)
    collection = firestore.client(app=app).collection(collection_name)
    exercise_name = data.get("exercise_name")
    matching_documents = []
    if isinstance(exercise_name, str) and exercise_name.strip():
        matching_documents = list(
            collection.where(
                "exercise_name",
                "==",
                exercise_name.strip(),
            )
            .limit(2)
            .stream()
        )
    if len(matching_documents) > 1:
        raise ValueError(
            f"Multiple Firestore exercises are named '{exercise_name}'. "
            "Rename one before saving."
        )
    document_reference = (
        matching_documents[0].reference
        if matching_documents
        else collection.document()
    )
    data["firestore_exercise_id"] = document_reference.id
    previous_data = (
        matching_documents[0].to_dict()
        if matching_documents
        and callable(getattr(matching_documents[0], "to_dict", None))
        else None
    )
    if not isinstance(previous_data, dict):
        previous_data = {}
    voice_urls, voice_content_types = upload_voice_files(
        document_reference.id,
        data,
        app,
        storage_bucket,
        previous_urls=previous_data.get("voice_storage_urls"),
        previous_content_types=previous_data.get(
            "voice_storage_content_types"
        ),
        previous_exercise_name=previous_data.get("exercise_name"),
    )
    data["voice_storage_urls"] = voice_urls
    data["voice_storage_content_types"] = voice_content_types
    document_reference.set(data, merge=True)
    delete_unreferenced_voice_files(
        document_reference.id,
        previous_data.get("voice_storage_urls", {}),
        voice_urls,
        app,
        storage_bucket,
        exercise_name=data.get("exercise_name"),
        previous_exercise_name=previous_data.get("exercise_name"),
    )
    if return_saved_exercise:
        return document_reference.id, deepcopy(data)
    return document_reference.id


def save_voice_files(
    exercise_name,
    swedish_audio_path,
    english_audio_path,
    service_account_path,
    storage_bucket,
    document_id=None,
    collection_name=COLLECTION_NAME,
):
    if not isinstance(exercise_name, str) or not exercise_name.strip():
        raise ValueError("An exercise name is required to save voice files.")
    if isinstance(swedish_audio_path, os.PathLike):
        swedish_audio_path = os.fspath(swedish_audio_path)
    if isinstance(english_audio_path, os.PathLike):
        english_audio_path = os.fspath(english_audio_path)
    if not isinstance(swedish_audio_path, str) or not swedish_audio_path.strip():
        raise ValueError("A Swedish voice MP3 path is required.")
    if not isinstance(english_audio_path, str) or not english_audio_path.strip():
        raise ValueError("An English voice MP3 path is required.")
    for language, audio_path in (
        ("Swedish", swedish_audio_path),
        ("English", english_audio_path),
    ):
        if not Path(audio_path).expanduser().is_file():
            raise FileNotFoundError(
                f"The generated {language} voice MP3 was not found:\n{audio_path}"
            )
    exercise_name = exercise_name.strip()
    _firebase_admin, app = get_firebase_app(service_account_path, storage_bucket)
    collection = firestore.client(app=app).collection(collection_name)
    if document_id:
        document_id = _validate_document_id(document_id)
        document_reference = collection.document(document_id)
        snapshot = document_reference.get()
        if not snapshot.exists:
            raise ValueError(
                f"Firestore exercise '{document_id}' was not found. "
                "Save the exercise before uploading its voice files."
            )
        previous_data = snapshot.to_dict()
        if (
            not isinstance(previous_data, dict)
            or previous_data.get("format") != "floorball-exercise"
        ):
            raise ValueError(
                f"Firestore document '{document_id}' is not a saved exercise."
            )
    else:
        matching_documents = list(
            collection.where(
                "exercise_name",
                "==",
                exercise_name,
            )
            .limit(2)
            .stream()
        )
        if len(matching_documents) > 1:
            raise ValueError(
                f"Multiple Firestore exercises are named '{exercise_name}'. "
                "Specify the Firestore exercise ID before uploading."
            )
        if not matching_documents:
            raise ValueError(
                f"Firestore exercise '{exercise_name}' was not found. "
                "Save the exercise before uploading its voice files."
            )
        snapshot = matching_documents[0]
        document_reference = snapshot.reference
        previous_data = snapshot.to_dict()
        if (
            not isinstance(previous_data, dict)
            or previous_data.get("format") != "floorball-exercise"
        ):
            raise ValueError(
                f"Firestore exercise '{exercise_name}' is not a saved exercise."
            )
    previous_name = previous_data.get("exercise_name")
    storage_exercise_name = (
        previous_name.strip()
        if isinstance(previous_name, str) and previous_name.strip()
        else exercise_name
    )
    voice_data = {
        "exercise_name": storage_exercise_name,
        "voice_audio_swedish": swedish_audio_path,
        "voice_audio_english": english_audio_path,
    }
    previous_urls = previous_data.get("voice_storage_urls", {})
    if not isinstance(previous_urls, dict):
        raise ValueError("The exercise contains invalid voice Storage metadata.")
    previous_content_types = previous_data.get(
        "voice_storage_content_types",
        {},
    )
    if not isinstance(previous_content_types, dict):
        raise ValueError("The exercise contains invalid voice Storage metadata.")
    voice_urls, voice_content_types = upload_voice_files(
        document_reference.id,
        voice_data,
        app,
        storage_bucket,
        previous_urls=previous_urls,
        previous_content_types=previous_content_types,
        fields=("voice_audio_swedish", "voice_audio_english"),
        previous_exercise_name=previous_name,
    )
    document_reference.set(
        {
            "voice_storage_urls": voice_urls,
            "voice_storage_content_types": voice_content_types,
        },
        merge=True,
    )
    delete_unreferenced_voice_files(
        document_reference.id,
        previous_urls,
        voice_urls,
        app,
        storage_bucket,
        exercise_name=storage_exercise_name,
        previous_exercise_name=previous_name,
    )
    return document_reference.id, voice_urls, voice_content_types


def list_exercises(
    service_account_path,
    storage_bucket,
    collection_name=COLLECTION_NAME,
):
    documents = _collection(
        service_account_path,
        storage_bucket,
        collection_name,
    ).stream()
    exercises = []
    for document in documents:
        data = document.to_dict()
        if not isinstance(data, dict) or data.get("format") != "floorball-exercise":
            continue
        data = deepcopy(data)
        data["firestore_exercise_id"] = document.id
        exercises.append((document.id, data))
    return sorted(
        exercises,
        key=lambda item: (
            str(item[1].get("exercise_name", "")).casefold(),
            item[0].casefold(),
        ),
    )


def get_exercise(
    document_id,
    service_account_path,
    storage_bucket,
    collection_name=COLLECTION_NAME,
):
    document_id = _validate_document_id(document_id)
    document = _collection(
        service_account_path,
        storage_bucket,
        collection_name,
    ).document(document_id).get()
    if not document.exists:
        return None

    data = document.to_dict()
    if not isinstance(data, dict) or data.get("format") != "floorball-exercise":
        return None
    data = deepcopy(data)
    data["firestore_exercise_id"] = document.id
    return data


def delete_exercise(document_id, service_account_path, storage_bucket):
    document_id = _validate_document_id(document_id)
    _collection(service_account_path, storage_bucket).document(document_id).delete()

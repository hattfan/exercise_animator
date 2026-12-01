from copy import deepcopy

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
    )
    if return_saved_exercise:
        return document_reference.id, deepcopy(data)
    return document_reference.id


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

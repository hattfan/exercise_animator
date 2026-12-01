import uuid
from pathlib import Path
from urllib.parse import quote


def upload_exercise_video_pair(
    firestore_exercise_id,
    swedish_video_path,
    english_video_path,
    service_account_path,
    storage_bucket,
):
    if not isinstance(firestore_exercise_id, str):
        raise ValueError("A valid Firestore exercise document ID is required.")
    exercise_id = firestore_exercise_id.strip()
    if not exercise_id or "/" in exercise_id or "\\" in exercise_id:
        raise ValueError("A valid Firestore exercise document ID is required.")

    bucket_name = str(storage_bucket).strip()
    if bucket_name.startswith("gs://"):
        bucket_name = bucket_name[5:]
    bucket_name = bucket_name.rstrip("/")
    if not bucket_name:
        raise ValueError("A Firebase Storage bucket name is required.")

    credential_path = Path(service_account_path)
    if not credential_path.is_file():
        raise FileNotFoundError(
            f"Firebase service-account file was not found:\n{credential_path}"
        )

    video_paths = {
        "swedish": Path(swedish_video_path),
        "english": Path(english_video_path),
    }
    for language, video_path in video_paths.items():
        if not video_path.is_file():
            raise FileNotFoundError(
                f"The {language} exercise video was not found:\n{video_path}"
            )

    try:
        from firebase_admin import firestore, storage
        from firebase_client import EXERCISE_COLLECTION_NAME, get_firebase_app
    except ImportError as error:
        raise RuntimeError(
            "Firebase uploads require firebase-admin. "
            "Install the project dependencies with: "
            "python -m pip install -r requirements.txt"
        ) from error

    firebase_admin, app = get_firebase_app(credential_path, bucket_name)

    bucket = storage.bucket(app=app)
    download_urls = {}
    storage_names = {
        "swedish": "video_swedish.mp4",
        "english": "video_english.mp4",
    }
    for language, video_path in video_paths.items():
        token = str(uuid.uuid4())
        object_name = (
            f"exercises/{exercise_id}/videos/{storage_names[language]}"
        )
        blob = bucket.blob(object_name)
        blob.metadata = {"firebaseStorageDownloadTokens": token}
        blob.upload_from_filename(str(video_path), content_type="video/mp4")
        encoded_object_name = quote(object_name, safe="")
        download_urls[language] = (
            "https://firebasestorage.googleapis.com/v0/b/"
            f"{bucket_name}/o/{encoded_object_name}?alt=media&token={token}"
        )

    firestore.client(app=app).collection(EXERCISE_COLLECTION_NAME).document(
        exercise_id
    ).update(
        {
            "videoUrlSwedish": download_urls["swedish"],
            "videoUrlEnglish": download_urls["english"],
        }
    )
    return download_urls

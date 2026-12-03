import os
import threading
from pathlib import Path

from app_paths import get_application_directory

APP_NAME = "exercise_animator"
EXERCISE_COLLECTION_NAME = "exerciseAnimator"
WEB_DRAWN_EXERCISE_COLLECTION_NAME = "webDrawnExercises"
FIREBASE_SERVICE_ACCOUNT_PATH = (
    get_application_directory()
    / "coacharn-5d339-firebase-adminsdk-vlui8-5534a3df2c.json"
)
FIREBASE_STORAGE_BUCKET = "coacharn-5d339.firebasestorage.app"
_APP_LOCK = threading.Lock()


def get_firebase_app(service_account_path, storage_bucket):
    credential_path = Path(service_account_path)
    running_on_cloud_run = bool(os.environ.get("K_SERVICE"))
    if not credential_path.is_file() and not running_on_cloud_run:
        raise FileNotFoundError(
            f"Firebase service-account file was not found:\n{credential_path}"
        )

    bucket_name = str(storage_bucket).strip()
    if bucket_name.startswith("gs://"):
        bucket_name = bucket_name[5:]
    bucket_name = bucket_name.rstrip("/")
    if not bucket_name:
        raise ValueError("A Firebase Storage bucket name is required.")

    try:
        import firebase_admin
        from firebase_admin import credentials
    except ImportError as error:
        raise RuntimeError(
            "Firebase features require firebase-admin. "
            "Install the project dependencies with: "
            "python -m pip install -r requirements.txt"
        ) from error

    with _APP_LOCK:
        try:
            app = firebase_admin.get_app(APP_NAME)
        except ValueError:
            credential = (
                credentials.Certificate(str(credential_path))
                if credential_path.is_file()
                else credentials.ApplicationDefault()
            )
            app = firebase_admin.initialize_app(
                credential,
                {"storageBucket": bucket_name},
                name=APP_NAME,
            )
        else:
            if app.options.get("storageBucket") != bucket_name:
                raise ValueError(
                    "Firebase was already initialized with a different Storage bucket."
                )

    return firebase_admin, app

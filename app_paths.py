import os
import sys
from pathlib import Path


SOURCE_DIRECTORY = Path(__file__).resolve().parent
RESOURCE_DIRECTORY = Path(
    getattr(sys, "_MEIPASS", SOURCE_DIRECTORY)
).resolve()
IS_FROZEN = bool(getattr(sys, "frozen", False))


def get_application_directory():
    if IS_FROZEN:
        return Path(sys.executable).resolve().parent
    return SOURCE_DIRECTORY


def get_user_data_directory():
    if not IS_FROZEN:
        return SOURCE_DIRECTORY
    local_app_data = Path(
        os.environ.get(
            "LOCALAPPDATA",
            str(Path.home() / "AppData" / "Local"),
        )
    )
    return local_app_data / "ExerciseAnimator"

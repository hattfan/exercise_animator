import os
import shutil
import subprocess
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"
SERVER_START_TIMEOUT_SECONDS = 20


def _server_is_running():
    try:
        with urlopen(OLLAMA_TAGS_URL, timeout=1) as response:
            return response.status == 200
    except (OSError, URLError):
        return False


def _find_ollama_executable():
    executable = shutil.which("ollama")
    if executable:
        return Path(executable)

    candidates = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(
            Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe"
        )
    program_files = os.environ.get("PROGRAMFILES")
    if program_files:
        candidates.append(Path(program_files) / "Ollama" / "ollama.exe")
    return next((path for path in candidates if path.is_file()), None)


def ensure_ollama_server():
    if _server_is_running():
        return False

    executable = _find_ollama_executable()
    if executable is None:
        raise FileNotFoundError(
            "Could not find Ollama. Install it to use local AI features."
        )

    creation_flags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "DETACHED_PROCESS", 0)
    )
    process = subprocess.Popen(
        [str(executable), "serve"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
        close_fds=True,
    )
    deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if _server_is_running():
            return True
        if process.poll() is not None:
            if _server_is_running():
                return False
            raise RuntimeError(
                f"Ollama server stopped during startup (exit code {process.returncode})."
            )
        time.sleep(0.25)
    raise RuntimeError(
        "Ollama did not start its local API server within "
        f"{SERVER_START_TIMEOUT_SECONDS} seconds."
    )

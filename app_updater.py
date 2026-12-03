import json
import math
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


GITHUB_RELEASE_API = (
    "https://api.github.com/repos/hattfan/exercise_animator/releases/latest"
)
UPDATE_CHECK_INTERVAL_SECONDS = 24 * 60 * 60
_VERSION_PATTERN = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_DOWNLOAD_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
}


@dataclass(frozen=True)
class UpdateRelease:
    version: str
    tag_name: str
    download_url: str
    size: int


def _version_tuple(version):
    match = _VERSION_PATTERN.fullmatch(str(version))
    if match is None:
        raise ValueError(f"Unsupported app version: {version!r}")
    return tuple(int(part) for part in match.groups())


def _validate_github_release_url(url, allowed_hosts, required_path_prefix=None):
    parsed_url = urlparse(url)
    if (
        parsed_url.scheme != "https"
        or parsed_url.hostname not in allowed_hosts
        or parsed_url.username is not None
        or parsed_url.password is not None
        or (
            required_path_prefix is not None
            and not parsed_url.path.startswith(required_path_prefix)
        )
    ):
        raise ValueError("The update download URL is not a trusted HTTPS URL.")


def get_latest_release(current_version, opener=None, timeout=8):
    current_version_tuple = _version_tuple(current_version)
    request = Request(
        GITHUB_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "ExerciseAnimator-Updater",
        },
    )
    open_url = opener or urlopen
    try:
        with open_url(request, timeout=timeout) as response:
            release_data = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        if error.code == 404:
            return None
        raise
    except (UnicodeError, json.JSONDecodeError) as error:
        raise RuntimeError(f"GitHub returned invalid release data: {error}") from error

    if not isinstance(release_data, dict):
        raise RuntimeError("GitHub returned an invalid release response.")
    tag_name = release_data.get("tag_name")
    release_version = str(tag_name or "").removeprefix("v")
    release_version_tuple = _version_tuple(release_version)
    if release_version_tuple <= current_version_tuple:
        return None

    expected_asset = f"ExerciseAnimator-Setup-{release_version}.exe"
    assets = release_data.get("assets")
    if not isinstance(assets, list):
        raise RuntimeError("The GitHub release has no installer assets.")
    matching_assets = [
        asset for asset in assets
        if isinstance(asset, dict) and asset.get("name") == expected_asset
    ]
    if len(matching_assets) != 1:
        raise RuntimeError(
            f"The GitHub release is missing {expected_asset}."
        )

    asset = matching_assets[0]
    download_url = asset.get("browser_download_url")
    _validate_github_release_url(
        str(download_url or ""),
        {"github.com"},
        "/hattfan/exercise_animator/releases/download/",
    )
    size = asset.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise RuntimeError(f"The GitHub release asset {expected_asset} has no valid size.")

    return UpdateRelease(
        version=release_version,
        tag_name=tag_name,
        download_url=download_url,
        size=size,
    )


def download_release_installer(
    release,
    download_directory=None,
    opener=None,
    timeout=30,
    progress_callback=None,
):
    _validate_github_release_url(
        release.download_url,
        {"github.com"},
        "/hattfan/exercise_animator/releases/download/",
    )
    directory = Path(download_directory or tempfile.gettempdir())
    directory.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix="ExerciseAnimator-update-",
        suffix=".part",
        dir=directory,
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    installer_path = temporary_path.with_suffix(".exe")
    open_url = opener or urlopen
    complete = False

    try:
        request = Request(
            release.download_url,
            headers={
                "Accept": "application/octet-stream",
                "User-Agent": "ExerciseAnimator-Updater",
            },
        )
        with open_url(request, timeout=timeout) as response:
            _validate_github_release_url(
                response.geturl(),
                _DOWNLOAD_HOSTS,
            )
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) != release.size:
                raise RuntimeError("The downloaded update has an unexpected size.")

            downloaded = 0
            with temporary_path.open("wb") as installer_file:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    installer_file.write(chunk)
                    downloaded += len(chunk)
                    if downloaded > release.size:
                        raise RuntimeError("The downloaded update is larger than expected.")
                    if progress_callback is not None:
                        progress_callback(downloaded, release.size)

        if downloaded != release.size:
            raise RuntimeError("The downloaded update is incomplete.")
        with temporary_path.open("rb") as installer_file:
            installer_signature = installer_file.read(2)
        if installer_signature != b"MZ":
            raise RuntimeError("The downloaded file is not a Windows installer.")

        os.replace(temporary_path, installer_path)
        complete = True
        return installer_path
    finally:
        if not complete:
            try:
                temporary_path.unlink()
            except FileNotFoundError:
                pass


def update_check_is_due(cache_path, now=None):
    cache_path = Path(cache_path)
    try:
        last_check = float(cache_path.read_text(encoding="ascii"))
    except FileNotFoundError:
        return True
    except (OSError, UnicodeError, ValueError):
        return True

    current_time = time.time() if now is None else now
    return not math.isfinite(last_check) or current_time < last_check or (
        current_time - last_check >= UPDATE_CHECK_INTERVAL_SECONDS
    )


def record_update_check(cache_path, now=None):
    cache_path = Path(cache_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    checked_at = time.time() if now is None else now
    cache_path.write_text(str(checked_at), encoding="ascii")

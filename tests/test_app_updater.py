import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import Mock

from app_updater import (
    GITHUB_RELEASE_API,
    UPDATE_CHECK_INTERVAL_SECONDS,
    UpdateRelease,
    download_release_installer,
    get_latest_release,
    record_update_check,
    update_check_is_due,
)


class FakeResponse(io.BytesIO):
    def __init__(self, content, url, headers=None):
        super().__init__(content)
        self._url = url
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def geturl(self):
        return self._url


class AppUpdaterTests(unittest.TestCase):
    def test_latest_release_returns_only_newer_matching_installer(self):
        release_payload = {
            "tag_name": "v1.0.2",
            "assets": [{
                "name": "ExerciseAnimator-Setup-1.0.2.exe",
                "browser_download_url": (
                    "https://github.com/hattfan/exercise_animator/releases/"
                    "download/v1.0.2/ExerciseAnimator-Setup-1.0.2.exe"
                ),
                "size": 120,
            }],
        }
        opener = Mock(side_effect=lambda *_args, **_kwargs: FakeResponse(
            json.dumps(release_payload).encode("utf-8"),
            GITHUB_RELEASE_API,
        ))

        release = get_latest_release("1.0.0", opener=opener)

        self.assertEqual(release.version, "1.0.2")
        self.assertEqual(release.size, 120)
        self.assertEqual(get_latest_release("1.0.2", opener=opener), None)

    def test_missing_release_is_treated_as_no_update(self):
        opener = Mock(side_effect=HTTPError(
            GITHUB_RELEASE_API,
            404,
            "No releases",
            {},
            None,
        ))

        self.assertIsNone(get_latest_release("1.0.0", opener=opener))

    def test_download_requires_complete_windows_executable(self):
        installer_data = b"MZinstaller"
        release = UpdateRelease(
            version="1.0.1",
            tag_name="v1.0.1",
            download_url=(
                "https://github.com/hattfan/exercise_animator/releases/"
                "download/v1.0.1/ExerciseAnimator-Setup-1.0.1.exe"
            ),
            size=len(installer_data),
        )
        opener = Mock(return_value=FakeResponse(
            installer_data,
            release.download_url,
            {"Content-Length": str(len(installer_data))},
        ))
        progress = Mock()

        with tempfile.TemporaryDirectory() as temporary_directory:
            installer_path = download_release_installer(
                release,
                download_directory=temporary_directory,
                opener=opener,
                progress_callback=progress,
            )

            self.assertEqual(Path(installer_path).read_bytes(), installer_data)
            self.assertEqual(progress.call_args.args, (len(installer_data), len(installer_data)))

    def test_download_rejects_untrusted_hosts_before_network_access(self):
        release = UpdateRelease(
            version="1.0.1",
            tag_name="v1.0.1",
            download_url="https://attacker.invalid/installer.exe",
            size=10,
        )
        opener = Mock()

        with self.assertRaises(ValueError):
            download_release_installer(release, opener=opener)

        opener.assert_not_called()

    def test_update_check_is_cached_for_one_day(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            cache_path = Path(temporary_directory) / "update-check"
            record_update_check(cache_path, now=1000)

            self.assertFalse(update_check_is_due(
                cache_path,
                now=1000 + UPDATE_CHECK_INTERVAL_SECONDS - 1,
            ))
            self.assertTrue(update_check_is_due(
                cache_path,
                now=1000 + UPDATE_CHECK_INTERVAL_SECONDS,
            ))


if __name__ == "__main__":
    unittest.main()

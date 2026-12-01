import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from firebase_voice_storage import (
    delete_unreferenced_voice_files,
    download_voice_files,
    is_valid_voice_download_url,
    upload_voice_files,
)


class FakeResponse(io.BytesIO):
    def __init__(self, content, url):
        super().__init__(content)
        self.headers = {
            "Content-Type": "audio/mpeg",
            "Content-Length": str(len(content)),
        }
        self._url = url

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def geturl(self):
        return self._url


class FirebaseVoiceStorageTests(unittest.TestCase):
    def test_upload_replaces_the_stable_voice_object_for_an_exercise(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            first_voice = root / "first.mp3"
            second_voice = root / "second.mp3"
            first_voice.write_bytes(b"first voice")
            second_voice.write_bytes(b"new voice")

            blob = Mock()
            bucket = types.SimpleNamespace(blob=Mock(return_value=blob))
            firebase_admin = types.ModuleType("firebase_admin")
            firebase_admin.storage = types.SimpleNamespace(
                bucket=Mock(return_value=bucket)
            )
            app = object()

            with patch.dict(sys.modules, {"firebase_admin": firebase_admin}):
                first_urls, _ = upload_voice_files(
                    "exercise-42",
                    {"voice_audio_swedish": str(first_voice)},
                    app,
                    "gs://demo-bucket",
                )
                second_urls, content_types = upload_voice_files(
                    "exercise-42",
                    {"voice_audio_swedish": str(second_voice)},
                    app,
                    "gs://demo-bucket",
                )

        bucket.blob.assert_called_with(
            "exercises/exercise-42/voices/voice_audio_swedish"
        )
        self.assertEqual(blob.upload_from_filename.call_count, 2)
        self.assertEqual(
            blob.upload_from_filename.call_args.args,
            (str(second_voice),),
        )
        self.assertNotEqual(
            first_urls["voice_audio_swedish"],
            second_urls["voice_audio_swedish"],
        )
        self.assertEqual(content_types["voice_audio_swedish"], "audio/mpeg")

    def test_download_caches_and_replaces_one_local_copy_per_voice_slot(self):
        download_url = (
            "https://firebasestorage.googleapis.com/v0/b/demo-bucket/o/"
            "exercises%2Fexercise-42%2Fvoices%2Fvoice_audio_swedish"
            "?alt=media&token=first"
        )
        updated_url = download_url.replace("first", "second")

        with tempfile.TemporaryDirectory() as temporary_directory:
            opener = Mock(side_effect=[
                FakeResponse(b"first", download_url),
                FakeResponse(b"latest", updated_url),
            ])
            exercise = {
                "firestore_exercise_id": "exercise-42",
                "voice_storage_urls": {
                    "voice_audio_swedish": download_url,
                },
                "voice_storage_content_types": {
                    "voice_audio_swedish": "audio/mpeg",
                },
            }
            with patch("firebase_voice_storage.urlopen", opener):
                first_download = download_voice_files(
                    exercise,
                    temporary_directory,
                    "demo-bucket",
                )
                latest_download = download_voice_files(
                    {
                        **exercise,
                        "voice_storage_urls": {
                            "voice_audio_swedish": updated_url,
                        },
                    },
                    temporary_directory,
                    "demo-bucket",
                )

            first_path = Path(first_download["voice_audio_swedish"])
            latest_path = Path(latest_download["voice_audio_swedish"])
            self.assertEqual(first_path, latest_path)
            self.assertEqual(latest_path.read_bytes(), b"latest")
            self.assertEqual(len(list(Path(temporary_directory).glob("*.mp3"))), 1)
            self.assertEqual(opener.call_count, 2)

    def test_download_url_must_target_this_exercise_voice_object(self):
        self.assertTrue(
            is_valid_voice_download_url(
                "https://firebasestorage.googleapis.com/v0/b/demo-bucket/o/"
                "exercises%2Fexercise-42%2Fvoices%2Fvoice_intro"
                "?alt=media&token=abc",
                "exercise-42",
                "demo-bucket",
                "voice_intro",
            )
        )
        self.assertFalse(
            is_valid_voice_download_url(
                "https://example.invalid/audio.mp3",
                "exercise-42",
                "demo-bucket",
                "voice_intro",
            )
        )
        self.assertFalse(
            is_valid_voice_download_url(
                "https://firebasestorage.googleapis.com/v0/b/demo-bucket/o/"
                "exercises%2Fother-exercise%2Fvoices%2Fvoice_intro"
                "?alt=media&token=abc",
                "exercise-42",
                "demo-bucket",
                "voice_intro",
            )
        )

    def test_removed_voice_is_deleted_only_after_reference_is_removed(self):
        previous_url = (
            "https://firebasestorage.googleapis.com/v0/b/demo-bucket/o/"
            "exercises%2Fexercise-42%2Fvoices%2Fvoice_audio_swedish"
            "?alt=media&token=old"
        )
        blob = Mock()
        blob.exists.return_value = True
        bucket = types.SimpleNamespace(blob=Mock(return_value=blob))
        firebase_admin = types.ModuleType("firebase_admin")
        firebase_admin.storage = types.SimpleNamespace(
            bucket=Mock(return_value=bucket)
        )

        with patch.dict(sys.modules, {"firebase_admin": firebase_admin}):
            delete_unreferenced_voice_files(
                "exercise-42",
                {"voice_audio_swedish": previous_url},
                {},
                object(),
                "gs://demo-bucket",
            )
            delete_unreferenced_voice_files(
                "exercise-42",
                {"voice_audio_swedish": previous_url},
                {"voice_audio_swedish": previous_url.replace("old", "new")},
                object(),
                "gs://demo-bucket",
            )

        blob.delete.assert_called_once_with()
        bucket.blob.assert_called_once_with(
            "exercises/exercise-42/voices/voice_audio_swedish"
        )


if __name__ == "__main__":
    unittest.main()

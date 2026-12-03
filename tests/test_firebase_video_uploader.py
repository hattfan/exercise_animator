import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from firebase_video_uploader import upload_exercise_video_pair
from floorball_sketch import (
    FloorballSketch,
    _portable_video_path,
    _resolve_video_path,
    _write_rendered_video_paths,
)


class FirebaseVideoUploaderTests(unittest.TestCase):
    def test_uploads_pair_with_persistent_download_urls_and_updates_exercise(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            credential_path = root / "service-account.json"
            swedish_path = root / "video_swedish.mp4"
            english_path = root / "video_english.mp4"
            for path in (credential_path, swedish_path, english_path):
                path.touch()

            app = types.SimpleNamespace(options={"storageBucket": "demo-bucket"})
            blobs = {}

            def create_blob(name):
                blob = Mock()
                blobs[name] = blob
                return blob

            bucket = types.SimpleNamespace(blob=create_blob)
            document = types.SimpleNamespace(update=Mock())
            collection = types.SimpleNamespace(document=Mock(return_value=document))
            firestore_client = types.SimpleNamespace(
                collection=Mock(return_value=collection)
            )
            firebase_admin = types.ModuleType("firebase_admin")
            firebase_admin.get_app = Mock(side_effect=ValueError("not initialized"))
            firebase_admin.initialize_app = Mock(return_value=app)
            firebase_admin.credentials = types.SimpleNamespace(
                Certificate=Mock(return_value="certificate")
            )
            firebase_admin.firestore = types.SimpleNamespace(
                client=Mock(return_value=firestore_client)
            )
            firebase_admin.storage = types.SimpleNamespace(
                bucket=Mock(return_value=bucket)
            )

            with patch.dict(sys.modules, {"firebase_admin": firebase_admin}):
                urls = upload_exercise_video_pair(
                    "exercise-42",
                    swedish_path,
                    english_path,
                    credential_path,
                    "gs://demo-bucket",
                )

        self.assertIn("exercises/exercise-42/videos/video_swedish.mp4", blobs)
        self.assertIn("exercises/exercise-42/videos/video_english.mp4", blobs)
        self.assertIn("token=", urls["swedish"])
        self.assertIn("token=", urls["english"])
        for blob in blobs.values():
            blob.upload_from_filename.assert_called_once()
            self.assertTrue(blob.metadata["firebaseStorageDownloadTokens"])
        document.update.assert_called_once_with(
            {
                "videoUrlSwedish": urls["swedish"],
                "videoUrlEnglish": urls["english"],
            }
        )
        firestore_client.collection.assert_called_once_with("exerciseAnimator")

    def test_rejects_upload_without_a_firestore_id_before_loading_credentials(self):
        with self.assertRaisesRegex(ValueError, "Firestore exercise document ID"):
            upload_exercise_video_pair(
                "",
                "swedish.mp4",
                "english.mp4",
                "service-account.json",
                "demo-bucket",
            )

    def test_upload_menu_and_action_require_a_firestore_id(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            video_path = Path(temporary_directory) / "video.mp4"
            video_path.touch()
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch._latest_render_firestore_id = ""
            sketch._firebase_uploading = False
            sketch.exercise_video_paths = {
                "swedish": str(video_path),
                "english": str(video_path),
            }
            sketch.render_menu = Mock()
            sketch.root = Mock()

            sketch._update_firebase_upload_menu_state()
            with patch("floorball_sketch.messagebox.showwarning") as showwarning:
                sketch._upload_latest_exercise_videos()

        sketch.render_menu.entryconfigure.assert_called_once_with(
            "Upload latest video pair to Firebase",
            state="disabled",
        )
        showwarning.assert_called_once()
        sketch.root.after.assert_not_called()


class RenderedVideoMetadataTests(unittest.TestCase):
    def test_video_paths_round_trip_from_application_relative_json_values(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            video_path = root / "renders" / "video.mp4"
            video_path.parent.mkdir()
            video_path.touch()
            with patch("floorball_sketch.__file__", str(root / "floorball_sketch.py")):
                portable_path = _portable_video_path(video_path)
                resolved_path = _resolve_video_path(portable_path)

        self.assertEqual(portable_path, "./renders/video.mp4")
        self.assertEqual(resolved_path, str(video_path.resolve()))

    def test_persists_both_video_paths_without_discarding_exercise_data(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            exercise_path = root / "Practice.json"
            swedish_path = root / "Practice_swedish.mp4"
            english_path = root / "Practice_english.mp4"
            original_data = {
                "format": "floorball-exercise",
                "firestore_exercise_id": "exercise-42",
                "players": [{"id": "R1"}],
            }
            exercise_path.write_text(
                json.dumps(original_data),
                encoding="utf-8",
            )
            swedish_path.touch()
            english_path.touch()

            updated = _write_rendered_video_paths(
                exercise_path,
                (swedish_path, english_path),
            )
            saved = json.loads(exercise_path.read_text(encoding="utf-8"))

        self.assertEqual(saved["players"], original_data["players"])
        self.assertEqual(saved["firestore_exercise_id"], "exercise-42")
        self.assertEqual(updated["video_path_swedish"], str(swedish_path.resolve()))
        self.assertEqual(updated["video_path_english"], str(english_path.resolve()))
        self.assertEqual(saved["video_path_swedish"], updated["video_path_swedish"])
        self.assertFalse(exercise_path.with_name("Practice.json.tmp").exists())

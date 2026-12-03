import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from firestore_exercise_store import (
    delete_exercise,
    get_exercise,
    list_exercises,
    save_exercise,
    save_voice_files,
)


def mock_firestore(collection):
    client = Mock()
    client.collection.return_value = collection
    query = Mock()
    query.limit.return_value = query
    query.stream.return_value = []
    collection.where.return_value = query
    return types.SimpleNamespace(), client


class FirestoreExerciseStoreTests(unittest.TestCase):
    def test_save_creates_document_and_stores_its_id(self):
        document = types.SimpleNamespace(id="generated-id", set=Mock())
        collection = Mock()
        collection.document.return_value = document
        app, client = mock_firestore(collection)
        exercise = {
            "format": "floorball-exercise",
            "exercise_name": "Practice",
            "firestore_exercise_id": "",
        }

        with patch(
            "firestore_exercise_store.get_firebase_app",
            return_value=(None, app),
        ), patch(
            "firestore_exercise_store.firestore.client",
            return_value=client,
        ):
            result = save_exercise(exercise, "service-account.json", "bucket")

        collection.document.assert_called_once_with()
        document.set.assert_called_once_with(
            {
                **exercise,
                "firestore_exercise_id": "generated-id",
                "voice_storage_urls": {},
                "voice_storage_content_types": {},
            },
            merge=True,
        )
        self.assertEqual(result, "generated-id")
        self.assertEqual(exercise["firestore_exercise_id"], "")
        client.collection.assert_called_once_with("exerciseAnimator")

    def test_save_overwrites_same_name_even_when_existing_id_differs(self):
        document_reference = types.SimpleNamespace(
            id="practice-id",
            set=Mock(),
        )
        document_snapshot = types.SimpleNamespace(
            id="practice-id",
            reference=document_reference,
        )
        collection = Mock()
        collection.document.return_value = document_reference
        app, client = mock_firestore(collection)
        collection.where.return_value.limit.return_value.stream.return_value = [
            document_snapshot
        ]
        exercise = {
            "format": "floorball-exercise",
            "exercise_name": "Practice",
            "firestore_exercise_id": "stale-id",
        }

        with patch(
            "firestore_exercise_store.get_firebase_app",
            return_value=(None, app),
        ), patch(
            "firestore_exercise_store.firestore.client",
            return_value=client,
        ):
            result = save_exercise(exercise, "service-account.json", "bucket")

        collection.document.assert_not_called()
        collection.where.assert_called_once_with(
            "exercise_name",
            "==",
            "Practice",
        )
        document_reference.set.assert_called_once_with(
            {
                **exercise,
                "firestore_exercise_id": "practice-id",
                "voice_storage_urls": {},
                "voice_storage_content_types": {},
            },
            merge=True,
        )
        self.assertEqual(result, "practice-id")

    def test_save_ignores_id_when_no_exercise_with_that_name_exists(self):
        document = types.SimpleNamespace(id="generated-id", set=Mock())
        collection = Mock()
        collection.document.return_value = document
        app, client = mock_firestore(collection)
        exercise = {
            "format": "floorball-exercise",
            "exercise_name": "Practice",
            "firestore_exercise_id": "stale-id",
        }

        with patch(
            "firestore_exercise_store.get_firebase_app",
            return_value=(None, app),
        ), patch(
            "firestore_exercise_store.firestore.client",
            return_value=client,
        ):
            result = save_exercise(exercise, "service-account.json", "bucket")

        collection.document.assert_called_once_with()
        document.set.assert_called_once_with(
            {
                **exercise,
                "firestore_exercise_id": "generated-id",
                "voice_storage_urls": {},
                "voice_storage_content_types": {},
            },
            merge=True,
        )
        self.assertEqual(result, "generated-id")

    def test_save_persists_uploaded_voice_storage_references(self):
        document = types.SimpleNamespace(id="generated-id", set=Mock())
        collection = Mock()
        collection.document.return_value = document
        app, client = mock_firestore(collection)
        exercise = {
            "format": "floorball-exercise",
            "exercise_name": "Practice",
            "voice_audio_swedish": "./voices/practice.mp3",
        }
        voice_urls = {
            "voice_audio_swedish": "https://storage.invalid/voice",
        }
        content_types = {"voice_audio_swedish": "audio/mpeg"}

        with patch(
            "firestore_exercise_store.get_firebase_app",
            return_value=(None, app),
        ), patch(
            "firestore_exercise_store.firestore.client",
            return_value=client,
        ), patch(
            "firestore_exercise_store.upload_voice_files",
            return_value=(voice_urls, content_types),
        ) as upload_voice:
            result = save_exercise(
                exercise,
                "service-account.json",
                "bucket",
                return_saved_exercise=True,
            )

        upload_voice.assert_called_once()
        upload_arguments = upload_voice.call_args
        self.assertEqual(upload_arguments.args[0], "generated-id")
        self.assertEqual(
            upload_arguments.args[1]["firestore_exercise_id"],
            "generated-id",
        )
        self.assertIs(upload_arguments.args[2], app)
        self.assertEqual(upload_arguments.args[3], "bucket")
        self.assertIsNone(upload_arguments.kwargs["previous_urls"])
        self.assertIsNone(upload_arguments.kwargs["previous_content_types"])
        document.set.assert_called_once_with(
            {
                **exercise,
                "firestore_exercise_id": "generated-id",
                "voice_storage_urls": voice_urls,
                "voice_storage_content_types": content_types,
            },
            merge=True,
        )
        self.assertEqual(
            result,
            (
                "generated-id",
                {
                    **exercise,
                    "firestore_exercise_id": "generated-id",
                    "voice_storage_urls": voice_urls,
                    "voice_storage_content_types": content_types,
                },
            ),
        )

    def test_save_removes_unreferenced_voice_after_saving_document(self):
        events = []
        document = types.SimpleNamespace(
            id="practice-id",
            set=Mock(side_effect=lambda *_args, **_kwargs: events.append("set")),
        )
        snapshot = types.SimpleNamespace(
            id="practice-id",
            reference=document,
            to_dict=lambda: {
                "voice_storage_urls": {
                    "voice_audio_swedish": "old-url",
                },
                "voice_storage_content_types": {
                    "voice_audio_swedish": "audio/mpeg",
                },
            },
        )
        collection = Mock()
        app, client = mock_firestore(collection)
        collection.where.return_value.limit.return_value.stream.return_value = [
            snapshot
        ]
        exercise = {
            "format": "floorball-exercise",
            "exercise_name": "Practice",
        }

        def cleanup(*_args, **_kwargs):
            events.append("cleanup")

        with patch(
            "firestore_exercise_store.get_firebase_app",
            return_value=(None, app),
        ), patch(
            "firestore_exercise_store.firestore.client",
            return_value=client,
        ), patch(
            "firestore_exercise_store.upload_voice_files",
            return_value=({}, {}),
        ), patch(
            "firestore_exercise_store.delete_unreferenced_voice_files",
            side_effect=cleanup,
        ) as delete_unreferenced:
            save_exercise(exercise, "service-account.json", "bucket")

        self.assertEqual(events, ["set", "cleanup"])
        delete_unreferenced.assert_called_once_with(
            "practice-id",
            {"voice_audio_swedish": "old-url"},
            {},
            app,
            "bucket",
            exercise_name="Practice",
            previous_exercise_name=None,
        )

    def test_save_voice_files_updates_only_existing_exercise_voice_metadata(self):
        with TemporaryDirectory() as temporary_directory:
            swedish_path = Path(temporary_directory) / "swedish.mp3"
            english_path = Path(temporary_directory) / "english.mp3"
            swedish_path.write_bytes(b"swedish")
            english_path.write_bytes(b"english")
            document = types.SimpleNamespace(
                id="practice-id",
                get=Mock(
                    return_value=types.SimpleNamespace(
                        exists=True,
                        to_dict=lambda: {
                            "format": "floorball-exercise",
                            "exercise_name": "Practice",
                            "description": "Keep this field untouched",
                            "voice_storage_urls": {
                                "voice_intro": "intro-url",
                            },
                            "voice_storage_content_types": {
                                "voice_intro": "audio/mpeg",
                            },
                        },
                    )
                ),
                set=Mock(),
            )
            collection = Mock()
            collection.document.return_value = document
            app, client = mock_firestore(collection)
            voice_urls = {
                "voice_intro": "intro-url",
                "voice_audio_swedish": "swedish-url",
                "voice_audio_english": "english-url",
            }
            content_types = {
                "voice_intro": "audio/mpeg",
                "voice_audio_swedish": "audio/mpeg",
                "voice_audio_english": "audio/mpeg",
            }

            with patch(
                "firestore_exercise_store.get_firebase_app",
                return_value=(None, app),
            ), patch(
                "firestore_exercise_store.firestore.client",
                return_value=client,
            ), patch(
                "firestore_exercise_store.upload_voice_files",
                return_value=(voice_urls, content_types),
            ) as upload_voice, patch(
                "firestore_exercise_store.delete_unreferenced_voice_files",
            ) as delete_unreferenced:
                result = save_voice_files(
                    "Practice",
                    swedish_path,
                    english_path,
                    "service-account.json",
                    "bucket",
                    document_id="practice-id",
                )

        self.assertEqual(
            result,
            ("practice-id", voice_urls, content_types),
        )
        document.set.assert_called_once_with(
            {
                "voice_storage_urls": voice_urls,
                "voice_storage_content_types": content_types,
            },
            merge=True,
        )
        upload_voice.assert_called_once_with(
            "practice-id",
            {
                "exercise_name": "Practice",
                "voice_audio_swedish": str(swedish_path),
                "voice_audio_english": str(english_path),
            },
            app,
            "bucket",
            previous_urls={
                "voice_intro": "intro-url",
            },
            previous_content_types={
                "voice_intro": "audio/mpeg",
            },
            fields=("voice_audio_swedish", "voice_audio_english"),
            previous_exercise_name="Practice",
        )
        delete_unreferenced.assert_called_once_with(
            "practice-id",
            {"voice_intro": "intro-url"},
            voice_urls,
            app,
            "bucket",
            exercise_name="Practice",
            previous_exercise_name="Practice",
        )

    def test_save_voice_files_does_not_create_missing_exercise(self):
        with TemporaryDirectory() as temporary_directory:
            swedish_path = Path(temporary_directory) / "swedish.mp3"
            english_path = Path(temporary_directory) / "english.mp3"
            swedish_path.write_bytes(b"swedish")
            english_path.write_bytes(b"english")
            collection = Mock()
            document = collection.document.return_value
            document.get.return_value = types.SimpleNamespace(
                exists=False,
                to_dict=lambda: None,
            )
            app, client = mock_firestore(collection)

            with patch(
                "firestore_exercise_store.get_firebase_app",
                return_value=(None, app),
            ), patch(
                "firestore_exercise_store.firestore.client",
                return_value=client,
            ), patch(
                "firestore_exercise_store.upload_voice_files",
            ) as upload_voice:
                with self.assertRaisesRegex(
                    ValueError,
                    "Save the exercise before uploading",
                ):
                    save_voice_files(
                        "Practice",
                        str(swedish_path),
                        str(english_path),
                        "service-account.json",
                        "bucket",
                        document_id="missing-id",
                    )

            document.set.assert_not_called()
            upload_voice.assert_not_called()

    def test_save_voice_files_resolves_a_unique_exercise_name_without_id(self):
        with TemporaryDirectory() as temporary_directory:
            swedish_path = Path(temporary_directory) / "swedish.mp3"
            english_path = Path(temporary_directory) / "english.mp3"
            swedish_path.write_bytes(b"swedish")
            english_path.write_bytes(b"english")
            document = types.SimpleNamespace(id="practice-id", set=Mock())
            snapshot = types.SimpleNamespace(
                id="practice-id",
                reference=document,
                to_dict=lambda: {
                    "format": "floorball-exercise",
                    "exercise_name": "Practice",
                },
            )
            collection = Mock()
            app, client = mock_firestore(collection)
            collection.where.return_value.limit.return_value.stream.return_value = [
                snapshot
            ]

            with patch(
                "firestore_exercise_store.get_firebase_app",
                return_value=(None, app),
            ), patch(
                "firestore_exercise_store.firestore.client",
                return_value=client,
            ), patch(
                "firestore_exercise_store.upload_voice_files",
                return_value=({}, {}),
            ), patch(
                "firestore_exercise_store.delete_unreferenced_voice_files",
            ):
                result = save_voice_files(
                    "Practice",
                    str(swedish_path),
                    str(english_path),
                    "service-account.json",
                    "bucket",
                )

        collection.where.assert_called_once_with(
            "exercise_name",
            "==",
            "Practice",
        )
        document.set.assert_called_once_with(
            {
                "voice_storage_urls": {},
                "voice_storage_content_types": {},
            },
            merge=True,
        )
        self.assertEqual(result, ("practice-id", {}, {}))

    def test_save_can_target_a_different_collection(self):
        document = types.SimpleNamespace(id="web-id", set=Mock())
        collection = Mock()
        collection.document.return_value = document
        app, client = mock_firestore(collection)
        exercise = {
            "format": "floorball-exercise",
            "exercise_name": "Web practice",
        }

        with patch(
            "firestore_exercise_store.get_firebase_app",
            return_value=(None, app),
        ), patch(
            "firestore_exercise_store.firestore.client",
            return_value=client,
        ):
            result = save_exercise(
                exercise,
                "service-account.json",
                "bucket",
                collection_name="webDrawnExercises",
            )

        client.collection.assert_called_once_with("webDrawnExercises")
        self.assertEqual(result, "web-id")

    def test_get_returns_exercise_with_its_document_id(self):
        document = types.SimpleNamespace(
            exists=True,
            id="web-id",
            to_dict=lambda: {
                "format": "floorball-exercise",
                "exercise_name": "Web practice",
            },
        )
        collection = Mock()
        collection.document.return_value.get.return_value = document
        app, client = mock_firestore(collection)

        with patch(
            "firestore_exercise_store.get_firebase_app",
            return_value=(None, app),
        ), patch(
            "firestore_exercise_store.firestore.client",
            return_value=client,
        ):
            exercise = get_exercise(
                "web-id",
                "service-account.json",
                "bucket",
                collection_name="webDrawnExercises",
            )

        collection.document.assert_called_once_with("web-id")
        client.collection.assert_called_once_with("webDrawnExercises")
        self.assertEqual(exercise["firestore_exercise_id"], "web-id")

    def test_save_rejects_multiple_same_named_exercises(self):
        collection = Mock()
        app, client = mock_firestore(collection)
        collection.where.return_value.limit.return_value.stream.return_value = [
            types.SimpleNamespace(id="practice-id"),
            types.SimpleNamespace(id="another-practice-id"),
        ]
        exercise = {
            "format": "floorball-exercise",
            "exercise_name": "Practice",
            "firestore_exercise_id": "",
        }

        with patch(
            "firestore_exercise_store.get_firebase_app",
            return_value=(None, app),
        ), patch(
            "firestore_exercise_store.firestore.client",
            return_value=client,
        ):
            with self.assertRaisesRegex(ValueError, "Multiple Firestore exercises"):
                save_exercise(exercise, "service-account.json", "bucket")

        collection.document.assert_not_called()

    def test_list_returns_exercises_with_document_ids_and_ignores_other_docs(self):
        practice = Mock()
        practice.id = "practice-id"
        practice.to_dict.return_value = {
            "format": "floorball-exercise",
            "exercise_name": "Practice",
        }
        unrelated = Mock()
        unrelated.id = "video-metadata"
        unrelated.to_dict.return_value = {"videoUrlSwedish": "https://example.invalid"}
        collection = Mock()
        collection.stream.return_value = [unrelated, practice]
        app, client = mock_firestore(collection)

        with patch(
            "firestore_exercise_store.get_firebase_app",
            return_value=(None, app),
        ), patch(
            "firestore_exercise_store.firestore.client",
            return_value=client,
        ):
            exercises = list_exercises("service-account.json", "bucket")

        self.assertEqual(
            exercises,
            [
                (
                    "practice-id",
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Practice",
                        "firestore_exercise_id": "practice-id",
                    },
                ),
            ],
        )

    def test_delete_requires_a_single_document_id(self):
        collection = Mock()
        app, client = mock_firestore(collection)

        with patch(
            "firestore_exercise_store.get_firebase_app",
            return_value=(None, app),
        ), patch(
            "firestore_exercise_store.firestore.client",
            return_value=client,
        ):
            delete_exercise("practice-id", "service-account.json", "bucket")

        collection.document.assert_called_once_with("practice-id")
        collection.document.return_value.delete.assert_called_once_with()
        with self.assertRaisesRegex(ValueError, "document ID"):
            delete_exercise("invalid/id", "service-account.json", "bucket")


if __name__ == "__main__":
    unittest.main()

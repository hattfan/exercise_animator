import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from floorball_sketch import (
    BALL_TO_SPACE,
    FloorballSketch,
    _compose_english_exercise_text,
    _english_exercise_name_from_text,
    _english_narration_from_text,
    _portable_audio_path,
    _resolve_audio_path,
)


class ExerciseSaveTests(unittest.TestCase):
    def test_firestore_exercises_are_loaded_once_and_reused_by_both_menus(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._firestore_exercises_cache = None
        sketch._firestore_exercises_cache_error = None
        sketch._firestore_exercises_loading = False
        sketch._firestore_exercises_pending_changes = {}
        sketch.status_var = Mock()
        sketch.root = Mock()
        sketch.root.after.side_effect = lambda _delay, callback, *args: callback(*args)
        sketch.firestore_exercises_menu = Mock()
        sketch.delete_firestore_exercises_menu = Mock()
        worker = Mock()
        exercises = [
            ("practice-id", {"exercise_name": "Practice"}),
            ("remove-id", {"exercise_name": "Remove"}),
        ]

        with patch("floorball_sketch.threading.Thread", return_value=worker) as thread:
            with patch(
                "firestore_exercise_store.list_exercises",
                return_value=exercises,
            ) as list_exercises:
                sketch._start_firestore_exercises_load()
                self.assertTrue(sketch._firestore_exercises_loading)
                thread.call_args.kwargs["target"]()
                sketch._populate_firestore_exercises_menu(
                    sketch.firestore_exercises_menu,
                )
                sketch._populate_firestore_exercises_menu(
                    sketch.delete_firestore_exercises_menu,
                    deleting=True,
                )

        thread.assert_called_once()
        worker.start.assert_called_once_with()
        list_exercises.assert_called_once()
        self.assertEqual(sketch._firestore_exercises_cache, exercises)

        sketch._update_firestore_exercise_cache(
            "practice-id",
            {"exercise_name": "Updated practice"},
        )
        sketch._update_firestore_exercise_cache("remove-id", None)
        sketch._populate_firestore_exercises_menu(
            sketch.firestore_exercises_menu,
        )
        list_exercises.assert_called_once()
        self.assertEqual(
            sketch._firestore_exercises_cache,
            [("practice-id", {"exercise_name": "Updated practice"})],
        )

    def test_firestore_cache_applies_changes_that_finish_before_initial_fetch(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._firestore_exercises_cache = None
        sketch._firestore_exercises_pending_changes = {}
        sketch._firestore_exercises_loading = False
        sketch.status_var = Mock()

        sketch._update_firestore_exercise_cache(
            "new-id",
            {"exercise_name": "New exercise"},
        )
        sketch._update_firestore_exercise_cache("deleted-id", None)
        sketch._firestore_exercises_loaded(
            [
                ("deleted-id", {"exercise_name": "Deleted exercise"}),
                ("existing-id", {"exercise_name": "Existing exercise"}),
            ],
            None,
        )

        self.assertEqual(
            sketch._firestore_exercises_cache,
            [
                ("existing-id", {"exercise_name": "Existing exercise"}),
                ("new-id", {"exercise_name": "New exercise"}),
            ],
        )

    def test_firestore_exercise_menu_labels_do_not_show_document_ids(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        menu = Mock()

        sketch._firestore_exercises_menu_loaded(
            menu,
            False,
            [("private-document-id", {"exercise_name": "Practice"})],
            None,
        )

        self.assertEqual(
            menu.add_command.call_args.kwargs["label"],
            "Practice",
        )

    def test_firestore_exercise_without_name_uses_non_id_fallback(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        menu = Mock()

        sketch._firestore_exercises_menu_loaded(
            menu,
            False,
            [("private-document-id", {"format": "floorball-exercise"})],
            None,
        )

        self.assertEqual(
            menu.add_command.call_args.kwargs["label"],
            "Unnamed exercise",
        )

    def test_voice_paths_under_voices_are_saved_relative_and_resolved(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            voices_directory = Path(temporary_directory) / "voices"
            voices_directory.mkdir()
            audio_path = voices_directory / "practice_swedish.mp3"
            audio_path.touch()

            with patch("floorball_sketch.VOICE_OUTPUT_DIRECTORY", voices_directory):
                stored_path = _portable_audio_path(str(audio_path))
                resolved_path = _resolve_audio_path(stored_path)

        self.assertEqual(stored_path, "./voices/practice_swedish.mp3")
        self.assertEqual(Path(resolved_path), audio_path)

    def test_exercise_data_persists_video_text_and_queue_size(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._timed_moves = lambda: sketch.moves
        sketch._ball_move_assignments = lambda: {}
        sketch.exercise_name_var = Mock()
        sketch.exercise_name_var.get.return_value = "Practice"
        sketch.exercise_name_swedish_var = Mock()
        sketch.exercise_name_swedish_var.get.return_value = "Övning"
        sketch.exercise_name_english_var = Mock()
        sketch.exercise_name_english_var.get.return_value = "Practice"
        sketch.firestore_exercise_id_var = Mock()
        sketch.firestore_exercise_id_var.get.return_value = "firestore-id-123"
        sketch.goal_placement_var = Mock()
        sketch.goal_placement_var.get.return_value = "None"
        sketch.voice_audio_var = Mock()
        sketch.voice_audio_var.get.return_value = ""
        sketch.voice_audio_swedish_var = Mock()
        sketch.voice_audio_swedish_var.get.return_value = ""
        sketch.voice_audio_english_var = Mock()
        sketch.voice_audio_english_var.get.return_value = ""
        sketch.voice_intro_var = Mock()
        sketch.voice_intro_var.get.return_value = ""
        sketch.voice_audio_text_source = ""
        sketch.voice_audio_text_widget = Mock()
        sketch.voice_audio_text_widget.get.return_value = "Svensk berättelsetext."
        sketch.voice_audio_text_english = ""
        sketch.voice_intro_text_source = ""
        sketch.voice_intro_text_english = ""
        sketch.music_audio_var = Mock()
        sketch.music_audio_var.get.return_value = ""
        sketch.show_movement_numbers_var = Mock()
        sketch.show_movement_numbers_var.get.return_value = True
        sketch._timeline_video_speed = 60.0
        sketch.background_path = Path("rink.png")
        sketch.players = []
        sketch.queues = [{
            "id": "RQ1",
            "team": "R",
            "number": 1,
            "player_count": 1,
            "x": 0.5,
            "y": 0.5,
        }]
        sketch.equipment = []
        sketch.balls = []
        sketch.moves = [
            {
                "order": 1,
                "type": "STEAL",
                "player": "R1",
                "target_player": "B1",
                "transfer_ball": True,
                "ball_id": "Ball2",
                "start_frame": 10,
                "end_frame": 20,
                "points": [(0.2, 0.5), (0.8, 0.5)],
            },
            {
                "order": 2,
                "type": "STEAL",
                "player": "R2",
                "target_player": "B2",
                "transfer_ball": False,
                "start_frame": 21,
                "end_frame": 30,
                "points": [(0.8, 0.5), (0.2, 0.5)],
            },
            {
                "order": 3,
                "type": BALL_TO_SPACE,
                "player": "R1",
                "ball_id": "Ball1",
                "start_frame": 31,
                "end_frame": 45,
                "points": [(0.2, 0.5), (0.6, 0.5)],
            },
        ]
        sketch.label_intervals = []
        sketch.video_text_overlays = [{
            "text": "Watch the pass",
            "quadrant": "top_left",
            "start_frame": 25,
            "end_frame": 73,
        }]
        sketch.label_intro_duration_seconds = 3.0
        sketch.label_intro_delay_applied = True
        sketch.pause_intervals = []
        sketch.gif_selected_quadrants = ("top_right",)

        with tempfile.TemporaryDirectory() as temporary_directory:
            voices_directory = Path(temporary_directory) / "voices"
            sketch.voice_audio_var.get.return_value = str(
                voices_directory / "practice_english.mp3"
            )
            sketch.voice_audio_swedish_var.get.return_value = str(
                voices_directory / "practice_swedish.mp3"
            )
            sketch.voice_audio_english_var.get.return_value = str(
                voices_directory / "practice_english.mp3"
            )
            with patch("floorball_sketch.VOICE_OUTPUT_DIRECTORY", voices_directory):
                exercise = sketch._exercise_data()

        self.assertEqual(exercise["video_text_overlays"], sketch.video_text_overlays)
        self.assertEqual(exercise["gif_selected_quadrants"], ["top_right"])
        self.assertEqual(exercise["queues"][0]["player_count"], 1)
        self.assertEqual(exercise["movements"][0]["ball_id"], "Ball2")
        self.assertTrue(exercise["movements"][0]["transfer_ball"])
        self.assertFalse(exercise["movements"][1]["transfer_ball"])
        self.assertNotIn("ball_id", exercise["movements"][1])
        self.assertEqual(exercise["movements"][2]["ball_id"], "Ball1")
        self.assertEqual(
            exercise["voice_audio_text_source"],
            "Svensk berättelsetext.",
        )
        self.assertEqual(exercise["exercise_name_swedish"], "Övning")
        self.assertEqual(exercise["exercise_name_english"], "Practice")
        self.assertEqual(exercise["firestore_exercise_id"], "firestore-id-123")
        self.assertEqual(exercise["voice_audio"], "./voices/practice_english.mp3")
        self.assertEqual(
            exercise["voice_audio_swedish"],
            "./voices/practice_swedish.mp3",
        )
        self.assertEqual(
            exercise["voice_audio_english"],
            "./voices/practice_english.mp3",
        )

    def test_english_exercise_name_is_part_of_the_english_text(self):
        english_text = _compose_english_exercise_text(
            "Flying 2v1",
            "Pass the ball to the open player.",
        )

        self.assertTrue(english_text.startswith("Exercise name: Flying 2v1."))
        self.assertEqual(_english_exercise_name_from_text(english_text), "Flying 2v1")
        self.assertEqual(
            _english_narration_from_text(english_text),
            "Pass the ball to the open player.",
        )
        self.assertEqual(
            _english_narration_from_text("Pass the ball to the open player."),
            "Pass the ball to the open player.",
        )

    def test_save_writes_the_named_exercise_to_firestore_not_the_local_folder(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = [{"id": "R1"}]
        sketch.queues = []
        sketch.exercise_name_var = Mock()
        exercise_name = {"value": "Old name"}
        sketch.exercise_name_var.get.side_effect = lambda: exercise_name["value"]
        sketch.exercise_name_var.set.side_effect = lambda value: exercise_name.update(
            value=value
        )
        sketch.firestore_exercise_id_var = Mock()
        sketch.firestore_exercise_id_var.get.return_value = ""
        sketch._firestore_exercises_cache = []
        sketch._firestore_exercises_pending_changes = {}
        sketch.status_var = Mock()
        sketch.root = Mock()
        sketch.root.after.side_effect = lambda _delay, callback, *args: callback(*args)
        exercise = {"format": "floorball-exercise", "exercise_name": "Practice"}
        sketch._exercise_data = Mock(return_value=exercise)
        sketch._update_firebase_upload_menu_state = Mock()
        worker = Mock()

        with patch(
            "floorball_sketch.simpledialog.askstring",
            return_value="Practice",
        ) as ask_name:
            with patch("floorball_sketch.threading.Thread", return_value=worker) as thread:
                with patch(
                    "firestore_exercise_store.save_exercise",
                    return_value=(
                        "practice-id",
                        {
                            **exercise,
                            "firestore_exercise_id": "practice-id",
                            "voice_storage_urls": {},
                            "voice_storage_content_types": {},
                        },
                    ),
                ) as save_exercise:
                    sketch._save_exercise()
                    thread.call_args.kwargs["target"]()

        ask_name.assert_called_once_with(
            "Floorball Exercise Sketch",
            "Exercise name:",
            initialvalue="Old name",
        )
        sketch.exercise_name_var.set.assert_called_once_with("Practice")
        sketch._exercise_data.assert_called_once_with()
        thread.assert_called_once()
        worker.start.assert_called_once_with()
        save_exercise.assert_called_once()
        self.assertEqual(
            save_exercise.call_args.args[0],
            exercise,
        )
        self.assertTrue(
            save_exercise.call_args.kwargs["return_saved_exercise"]
        )
        self.assertEqual(sketch.firestore_exercise_id_var.set.call_args.args[0], "practice-id")
        self.assertEqual(
            sketch._firestore_exercises_cache,
            [
                (
                    "practice-id",
                    {
                        **exercise,
                        "firestore_exercise_id": "practice-id",
                        "voice_storage_urls": {},
                        "voice_storage_content_types": {},
                    },
                )
            ],
        )
        self.assertFalse(sketch._firestore_exercise_saving)
        self.assertIsNone(sketch._loaded_exercise_json_path)
        sketch.status_var.set.assert_any_call("Saving exercise to Firestore...")
        sketch.status_var.set.assert_called_with(
            "Saved exercise to Firestore (practice-id)."
        )

    def test_canceling_the_name_prompt_does_not_save(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = [{"id": "R1"}]
        sketch.queues = []
        sketch.exercise_name_var = Mock()
        sketch.exercise_name_var.get.return_value = "Existing name"
        sketch._write_exercise = Mock()

        with patch("floorball_sketch.simpledialog.askstring", return_value=None):
            sketch._save_exercise()

        sketch._write_exercise.assert_not_called()
        sketch.exercise_name_var.set.assert_not_called()

    def test_loading_another_file_warns_and_keeps_current_exercise_when_canceled(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.root = Mock()
        sketch._firestore_exercise_saving = False
        sketch._exercise_data = Mock(return_value={"exercise_name": "Changed"})
        sketch._saved_exercise_snapshot = sketch._exercise_snapshot(
            {"exercise_name": "Original"}
        )

        with patch(
            "floorball_sketch.messagebox.askyesno",
            return_value=False,
        ) as confirm:
            with patch("builtins.open") as open_file:
                sketch._load_exercise(selected_path=Path("another-exercise.json"))

        confirm.assert_called_once()
        open_file.assert_not_called()

    def test_deleting_an_exercise_requires_confirmation(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.status_var = Mock()

        with tempfile.TemporaryDirectory() as temporary_directory:
            exercise_directory = Path(temporary_directory) / "exercise_json"
            exercise_directory.mkdir()
            exercise_path = exercise_directory / "Practice.json"
            exercise_path.write_text("{}", encoding="utf-8")
            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                with patch("floorball_sketch.messagebox.askyesno", return_value=False) as confirm:
                    sketch._delete_exercise(exercise_path)

            confirm.assert_called_once_with(
                "Floorball Exercise Sketch",
                "Delete 'Practice'? This cannot be undone.",
            )
            self.assertTrue(exercise_path.exists())
            sketch.status_var.set.assert_not_called()

    def test_confirmed_delete_removes_the_exercise_file(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.status_var = Mock()

        with tempfile.TemporaryDirectory() as temporary_directory:
            exercise_directory = Path(temporary_directory) / "exercise_json"
            exercise_directory.mkdir()
            exercise_path = exercise_directory / "Practice.json"
            exercise_path.write_text("{}", encoding="utf-8")
            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                with patch("floorball_sketch.messagebox.askyesno", return_value=True):
                    sketch._delete_exercise(exercise_path)

            self.assertFalse(exercise_path.exists())
            sketch.status_var.set.assert_called_once_with(
                "Deleted exercise 'Practice'."
            )


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from floorball_sketch import FloorballSketch


class ExerciseSaveTests(unittest.TestCase):
    def test_exercise_data_persists_video_text_and_queue_size(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._timed_moves = lambda: []
        sketch._ball_move_assignments = lambda: {}
        sketch.exercise_name_var = Mock()
        sketch.exercise_name_var.get.return_value = "Practice"
        sketch.goal_placement_var = Mock()
        sketch.goal_placement_var.get.return_value = "None"
        sketch.voice_audio_var = Mock()
        sketch.voice_audio_var.get.return_value = ""
        sketch.voice_intro_var = Mock()
        sketch.voice_intro_var.get.return_value = ""
        sketch.voice_audio_text_source = ""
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
        sketch.moves = []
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

        exercise = sketch._exercise_data()

        self.assertEqual(exercise["video_text_overlays"], sketch.video_text_overlays)
        self.assertEqual(exercise["queues"][0]["player_count"], 1)

    def test_save_uses_the_exercise_json_folder_and_safe_exercise_name(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = [{"id": "R1"}]
        sketch.queues = []
        sketch.exercise_name_var = Mock()
        exercise_name = {"value": "Old name"}
        sketch.exercise_name_var.get.side_effect = lambda: exercise_name["value"]
        sketch.exercise_name_var.set.side_effect = lambda value: exercise_name.update(
            value=value
        )
        sketch.status_var = Mock()
        written_exercises = []

        def write_exercise(path):
            written_exercises.append((path, sketch.exercise_name_var.get()))

        with tempfile.TemporaryDirectory() as temporary_directory:
            exercise_directory = Path(temporary_directory) / "exercise_json"
            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                with patch(
                    "floorball_sketch.simpledialog.askstring",
                    return_value="../Practice: A/B",
                ) as ask_name:
                    sketch._write_exercise = write_exercise
                    sketch._save_exercise()

                    saved_path = exercise_directory / "Practice_ A_B.json"
                    ask_name.assert_called_once_with(
                        "Floorball Exercise Sketch",
                        "Exercise name:",
                        initialvalue="Old name",
                    )
                    sketch.exercise_name_var.set.assert_called_once_with(
                        "../Practice: A/B"
                    )
                    self.assertEqual(
                        written_exercises,
                        [(saved_path, "../Practice: A/B")],
                    )
                    self.assertTrue(exercise_directory.is_dir())
                    sketch.status_var.set.assert_called_once_with(
                        f"Saved exercise to {saved_path}"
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

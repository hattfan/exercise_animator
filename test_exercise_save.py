import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from floorball_sketch import FloorballSketch


class ExerciseSaveTests(unittest.TestCase):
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

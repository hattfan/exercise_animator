import unittest
from types import SimpleNamespace

from floorball_sketch import FloorballSketch


class FakeVariable:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


class GoalPlacementExportTests(unittest.TestCase):
    def test_selected_goal_placement_is_exported_as_a_stable_value(self):
        for label, value in (
            ("None", "none"),
            ("2 goals (standard)", "both"),
            ("Left goal", "left"),
            ("Right goal", "right"),
        ):
            with self.subTest(label=label):
                sketch = FloorballSketch.__new__(FloorballSketch)
                sketch.goal_placement_var = FakeVariable(label)
                sketch.exercise_name_var = FakeVariable("Exercise")
                sketch.voice_audio_var = FakeVariable("")
                sketch.voice_intro_var = FakeVariable("")
                sketch.music_audio_var = FakeVariable("")
                sketch.background_path = SimpleNamespace(name="rink.jpg")
                sketch.players = []
                sketch.queues = []
                sketch.equipment = []
                sketch.balls = []
                sketch._timed_moves = lambda: []
                sketch._ball_move_assignments = lambda: {}

                self.assertEqual(sketch._exercise_data()["goal_placement"], value)


if __name__ == "__main__":
    unittest.main()

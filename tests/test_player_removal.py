import unittest

from floorball_sketch import FloorballSketch


class FakeVariable:
    def __init__(self):
        self.value = ""

    def set(self, value):
        self.value = value


class PlayerRemovalTests(unittest.TestCase):
    def make_sketch(self, selected_id):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = [
            {"id": "R1"},
            {"id": "RGK1", "role": "goalkeeper"},
            {"id": "C1", "role": "coach"},
            {"id": "B1"},
        ]
        sketch.selected_player = selected_id
        sketch.moves = [
            {"order": 1, "player": selected_id, "receiver": "B1"},
            {"order": 2, "player": "B1", "receiver": selected_id},
            {"order": 3, "player": "B1"},
        ]
        sketch.balls = [
            {"id": "Ball1", "player": selected_id},
            {"id": "Ball2", "player": "B1"},
        ]
        sketch.selected_timeline_moves = sketch.moves[:2]
        sketch.selected_timeline_move = sketch.moves[0]
        sketch.undo_stack = []
        sketch.status_var = FakeVariable()
        sketch._record_undo = lambda: sketch.undo_stack.append("undo")
        sketch._refresh_players = lambda: None
        sketch._draw = lambda: None
        sketch._draw_timeline = lambda: None
        return sketch

    def test_removes_selected_player_goalkeeper_or_coach_and_related_data(self):
        for selected_id in ("R1", "RGK1", "C1"):
            with self.subTest(selected_id=selected_id):
                sketch = self.make_sketch(selected_id)

                sketch._delete_selected_player()

                self.assertNotIn(selected_id, [player["id"] for player in sketch.players])
                self.assertEqual([move["order"] for move in sketch.moves], [3])
                self.assertEqual([ball["id"] for ball in sketch.balls], ["Ball2"])
                self.assertEqual(sketch.selected_player, None)
                self.assertEqual(sketch.selected_timeline_moves, [])
                self.assertIsNone(sketch.selected_timeline_move)
                self.assertEqual(sketch.undo_stack, ["undo"])

    def test_requires_a_selected_player(self):
        sketch = self.make_sketch("missing")

        sketch._delete_selected_player()

        self.assertEqual(len(sketch.players), 4)
        self.assertEqual(sketch.undo_stack, [])
        self.assertIn("Select a player", sketch.status_var.value)


if __name__ == "__main__":
    unittest.main()

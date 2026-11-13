import unittest

from floorball_sketch import FloorballSketch


class FakeVariable:
    def __init__(self, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class PlayerTeamChangeTests(unittest.TestCase):
    def make_sketch(self, players):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = players
        sketch.moves = []
        sketch.balls = []
        sketch.selected_player = players[0]["id"]
        sketch.next_player = {"R": 2, "B": 2}
        sketch.next_goalkeeper = {"R": 2, "B": 2}
        sketch.next_coach = 2
        sketch.player_number_var = FakeVariable("")
        sketch.receiver_var = FakeVariable("—")
        sketch.status_var = FakeVariable()
        sketch.undo_stack = []
        sketch._record_undo = lambda: sketch.undo_stack.append("undo")
        sketch._refresh_players = lambda: None
        sketch._draw = lambda: None
        sketch._draw_timeline = lambda: None
        return sketch

    def test_switch_preserves_existing_movements_and_snapshots_their_color(self):
        sketch = self.make_sketch([
            {"id": "R1", "team": "R", "number": 1},
            {"id": "R2", "team": "R", "number": 2},
        ])
        sketch.moves = [
            {"player": "R1", "receiver": "R2"},
            {"player": "R2", "receiver": "R1"},
        ]
        sketch.balls = [{"id": "Ball1", "player": "R1"}]
        sketch.receiver_var.set("R1")

        sketch._switch_selected_player_team()

        player = sketch.players[0]
        self.assertEqual((player["id"], player["team"], player["number"]), ("R1", "B", 1))
        self.assertEqual(sketch.moves, [
            {"player": "R1", "receiver": "R2", "color_team": "R"},
            {"player": "R2", "receiver": "R1"},
        ])
        self.assertEqual(sketch.balls[0]["player"], "R1")
        self.assertEqual(sketch.selected_player, "R1")
        self.assertEqual(sketch.receiver_var.get(), "R1")
        self.assertEqual(sketch._movement_color(sketch.moves[0]), "#d94a4a")
        self.assertEqual(
            sketch._movement_color({"player": "R1"}),
            "#4d8fe0",
        )
        self.assertEqual(sketch.undo_stack, ["undo"])

    def test_switch_uses_an_unused_target_team_number(self):
        sketch = self.make_sketch([
            {"id": "R1", "team": "R", "number": 1},
            {"id": "B1", "team": "B", "number": 1},
        ])

        sketch._switch_selected_player_team()

        self.assertEqual(
            (sketch.players[0]["id"], sketch.players[0]["team"], sketch.players[0]["number"]),
            ("R1", "B", 2),
        )
        self.assertEqual(sketch.next_player["B"], 3)

    def test_repeated_switches_preserve_each_movements_original_color(self):
        sketch = self.make_sketch([
            {"id": "R1", "team": "R", "number": 1},
        ])
        sketch.moves = [{"player": "R1", "type": "RUN"}]

        sketch._switch_selected_player_team()
        sketch.moves.append({"player": "R1", "type": "BACKRUN"})
        sketch._switch_selected_player_team()

        self.assertEqual(
            [move["color_team"] for move in sketch.moves],
            ["R", "B"],
        )
        self.assertEqual(
            sketch._movement_color({"player": "R1"}),
            "#d94a4a",
        )

    def test_coach_cannot_be_switched(self):
        sketch = self.make_sketch([
            {"id": "C1", "team": "C", "number": 1, "role": "coach"},
        ])

        sketch._switch_selected_player_team()

        self.assertEqual(sketch.players[0]["id"], "C1")
        self.assertEqual(sketch.players[0]["team"], "C")
        self.assertEqual(sketch.undo_stack, [])
        self.assertIn("Coaches cannot", sketch.status_var.get())

    def test_manual_renumber_updates_player_references(self):
        sketch = self.make_sketch([
            {"id": "R1", "team": "R", "number": 1},
            {"id": "R2", "team": "R", "number": 2},
        ])
        sketch.moves = [{"player": "R1", "receiver": "R2"}]
        sketch.balls = [{"id": "Ball1", "player": "R1"}]
        sketch.receiver_var.set("R1")
        sketch.player_number_var.set("5")

        sketch._set_selected_player_number()

        self.assertEqual(
            (sketch.players[0]["id"], sketch.players[0]["number"]),
            ("R5", 5),
        )
        self.assertEqual(sketch.moves, [{"player": "R5", "receiver": "R2"}])
        self.assertEqual(sketch.balls[0]["player"], "R5")
        self.assertEqual(sketch.selected_player, "R5")
        self.assertEqual(sketch.receiver_var.get(), "R5")
        self.assertEqual(sketch.next_player["R"], 6)

    def test_manual_renumber_rejects_an_existing_number(self):
        sketch = self.make_sketch([
            {"id": "R1", "team": "R", "number": 1},
            {"id": "R5", "team": "R", "number": 5},
        ])
        sketch.player_number_var.set("5")

        sketch._set_selected_player_number()

        self.assertEqual(sketch.players[0]["id"], "R1")
        self.assertEqual(sketch.undo_stack, [])
        self.assertIn("R5 already exists", sketch.status_var.get())


if __name__ == "__main__":
    unittest.main()

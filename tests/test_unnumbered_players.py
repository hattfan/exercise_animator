import unittest
from types import SimpleNamespace

from floorball_sketch import FloorballSketch


class FakeVariable:
    def __init__(self, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class UnnumberedPlayerTests(unittest.TestCase):
    def make_sketch(self, team):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.mode = "add_U" + team
        sketch.players = []
        sketch.moves = []
        sketch.balls = []
        sketch.queues = []
        sketch.next_player = {"R": 1, "B": 1, "Y": 1}
        sketch.next_unnumbered = {"R": 1, "B": 1, "Y": 1}
        sketch.next_goalkeeper = {"R": 1, "B": 1}
        sketch.next_coach = 1
        sketch.next_queue = {"R": 1, "B": 1}
        sketch.queue_player_count = 3
        sketch.player_number_var = FakeVariable("")
        sketch.selected_player = None
        sketch.selected_queue = None
        sketch.selected_timeline_move = None
        sketch.selected_timeline_moves = []
        sketch.selected_timeline_ball = None
        sketch._placing_player = None
        sketch._placement_start = None
        sketch.frame_var = FakeVariable(1)
        sketch.status_var = FakeVariable()
        sketch._zoomed_canvas_rect = lambda: (0, 0, 100, 100)
        sketch._to_norm = lambda _x, _y: (0.5, 0.5)
        sketch._record_undo = lambda: None
        sketch._update_mode_buttons = lambda: None
        sketch._refresh_players = lambda: None
        sketch._draw = lambda: None
        sketch._draw_timeline = lambda: None
        sketch._update_player_ball_controls = lambda: None
        return sketch

    def test_can_add_unnumbered_players_for_all_three_teams(self):
        for team in ("R", "B", "Y"):
            with self.subTest(team=team):
                sketch = self.make_sketch(team)
                sketch._mouse_down(SimpleNamespace(x=50, y=50))

                player = sketch.players[0]
                self.assertEqual(player["team"], team)
                self.assertEqual(player["id"], team + "U1")
                self.assertFalse(player["numbered"])
                self.assertEqual(FloorballSketch._player_label(player), team + "U1")
                self.assertEqual(
                    sketch._player_color(player["id"]),
                    {"R": "#d94a4a", "B": "#4d8fe0", "Y": "#e0b400"}[team],
                )

    def test_unnumbered_player_ids_do_not_repeat(self):
        sketch = self.make_sketch("Y")
        sketch.players.append({"id": "YU1"})

        sketch._mouse_down(SimpleNamespace(x=50, y=50))

        self.assertEqual(sketch.players[-1]["id"], "YU2")

    def test_queue_records_one_or_three_idle_players_without_adding_pass_targets(self):
        for player_count in (1, 3):
            with self.subTest(player_count=player_count):
                sketch = self.make_sketch("R")
                sketch.mode = "add_QR"
                sketch.queue_player_count = player_count

                sketch._mouse_down(SimpleNamespace(x=50, y=50))

                self.assertEqual(sketch.queues[0]["player_count"], player_count)
                self.assertEqual(sketch.players, [])

    def test_numbered_player_uses_the_first_available_number(self):
        sketch = self.make_sketch("R")
        sketch.mode = "add_R"
        sketch.players = [
            {"id": f"R{number}", "team": "R", "number": number}
            for number in range(1, 7)
        ]
        sketch.next_player["R"] = 8
        sketch.selected_player = "R5"
        sketch._delete_selected_player()
        sketch.selected_player = "R6"
        sketch._delete_selected_player()

        sketch._mouse_down(SimpleNamespace(x=50, y=50))

        self.assertEqual(sketch.players[-1]["id"], "R5")
        self.assertEqual(sketch.players[-1]["number"], 5)

    def test_numbered_player_can_use_a_manual_number(self):
        sketch = self.make_sketch("B")
        sketch.mode = "add_B"
        sketch.player_number_var.set("12")

        sketch._mouse_down(SimpleNamespace(x=50, y=50))

        self.assertEqual(sketch.players[0]["id"], "B12")
        self.assertEqual(sketch.players[0]["number"], 12)
        self.assertEqual(sketch.player_number_var.get(), "")

    def test_duplicate_manual_number_is_rejected(self):
        sketch = self.make_sketch("R")
        sketch.mode = "add_R"
        sketch.players = [{"id": "R5", "team": "R", "number": 5}]
        sketch.player_number_var.set("5")

        sketch._mouse_down(SimpleNamespace(x=50, y=50))

        self.assertEqual(len(sketch.players), 1)
        self.assertIn("R5 already exists", sketch.status_var.get())

    def test_switching_unnumbered_player_cycles_through_all_teams(self):
        sketch = self.make_sketch("R")
        sketch._mouse_down(SimpleNamespace(x=50, y=50))
        player = sketch.players[0]
        sketch.selected_player = player["id"]

        sketch._switch_selected_player_team()
        self.assertEqual(player["team"], "B")
        sketch._switch_selected_player_team()
        self.assertEqual(player["team"], "Y")
        self.assertEqual(player["id"], "RU1")
        self.assertFalse(player["numbered"])


if __name__ == "__main__":
    unittest.main()

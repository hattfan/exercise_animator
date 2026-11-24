import unittest
from unittest.mock import Mock

from floorball_sketch import FloorballSketch


class PlayerVisibilityTests(unittest.TestCase):
    def make_sketch(self, players):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = players
        sketch.status_var = Mock()
        sketch._record_undo = Mock()
        sketch._draw = Mock()
        sketch._draw_visibility_icons = Mock()
        return sketch

    def test_hide_all_hides_players_and_arrows(self):
        sketch = self.make_sketch([{"id": "R1"}, {"id": "B1"}])

        sketch._toggle_all_player_visibility()

        self.assertEqual(
            [player["show_paths"] for player in sketch.players],
            [False, False],
        )
        sketch._record_undo.assert_called_once_with()
        sketch._draw.assert_called_once_with()
        sketch.status_var.set.assert_called_once_with(
            "All players and arrows hidden."
        )

    def test_unhide_all_shows_every_player_when_visibility_is_mixed(self):
        sketch = self.make_sketch([
            {"id": "R1", "show_paths": False},
            {"id": "B1", "show_paths": True},
        ])

        sketch._toggle_all_player_visibility()

        self.assertEqual(
            [player["show_paths"] for player in sketch.players],
            [True, True],
        )
        sketch._record_undo.assert_called_once_with()
        sketch.status_var.set.assert_called_once_with(
            "All players and arrows shown."
        )

    def test_empty_player_list_does_not_record_an_undo(self):
        sketch = self.make_sketch([])

        sketch._toggle_all_player_visibility()

        sketch._record_undo.assert_not_called()
        sketch._draw.assert_not_called()


if __name__ == "__main__":
    unittest.main()

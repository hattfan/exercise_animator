import json
import unittest
from io import BytesIO
from unittest.mock import patch

from local_ai import (
    DEFAULT_OLLAMA_MODEL,
    OLLAMA_CHAT_URL,
    build_movement_plan,
    request_movement_suggestion,
)


class LocalAiMovementPlanTests(unittest.TestCase):
    def setUp(self):
        self.players = [{"id": "R1"}, {"id": "B1"}]
        self.starting_positions = {"R1": (0.2, 0.5), "B1": (0.8, 0.5)}

    @staticmethod
    def action(move_type, player, target=None, receiver=None, outcome="GOAL"):
        return {
            "type": move_type,
            "player": player,
            "receiver": receiver,
            "target": target,
            "waypoints": [],
            "outcome": outcome,
        }

    def test_builds_sequential_moves_and_updates_player_positions(self):
        suggestion = {
            "actions": [
                self.action("RUN", "R1", target=[0.6, 0.5]),
                self.action("PASS", "R1", receiver="B1"),
                self.action("SHOT", "B1", target=[0.95, 0.5]),
            ]
        }

        moves = build_movement_plan(
            suggestion,
            self.players,
            self.starting_positions,
            first_frame=20,
            first_order=4,
            duration_for_path=lambda _points, _move_type: 10,
        )

        self.assertEqual([move["order"] for move in moves], [4, 5, 6])
        self.assertEqual(
            [(move["start_frame"], move["end_frame"]) for move in moves],
            [(20, 30), (31, 41), (42, 52)],
        )
        self.assertEqual(moves[1]["points"], [(0.6, 0.5), (0.8, 0.5)])
        self.assertEqual(moves[2]["points"][0], (0.8, 0.5))

    def test_rejects_coordinates_outside_the_rink(self):
        with self.assertRaisesRegex(ValueError, "from 0 to 1"):
            build_movement_plan(
                {"actions": [self.action("RUN", "R1", target=[1.1, 0.5])]},
                self.players,
                self.starting_positions,
                first_frame=1,
                first_order=1,
                duration_for_path=lambda _points, _move_type: 10,
            )

    def test_rejects_passes_to_unknown_players(self):
        with self.assertRaisesRegex(ValueError, "another existing player"):
            build_movement_plan(
                {"actions": [self.action("PASS", "R1", receiver="B2")]},
                self.players,
                self.starting_positions,
                first_frame=1,
                first_order=1,
                duration_for_path=lambda _points, _move_type: 10,
            )


class LocalAiRequestTests(unittest.TestCase):
    @patch("local_ai.urlopen")
    def test_uses_local_ollama_and_parses_structured_output(self, mock_urlopen):
        suggestion = {"actions": []}
        mock_urlopen.return_value = BytesIO(
            json.dumps({
                "message": {"content": json.dumps(suggestion)},
            }).encode("utf-8")
        )

        result = request_movement_suggestion(
            "R1 runs forward.",
            [{"id": "R1", "position": [0.2, 0.5]}],
            [],
            "none",
        )

        self.assertEqual(result, suggestion)
        request = mock_urlopen.call_args.args[0]
        request_data = json.loads(request.data)
        self.assertEqual(request.full_url, OLLAMA_CHAT_URL)
        self.assertEqual(request_data["model"], DEFAULT_OLLAMA_MODEL)
        self.assertNotIn("Authorization", request.headers)


if __name__ == "__main__":
    unittest.main()

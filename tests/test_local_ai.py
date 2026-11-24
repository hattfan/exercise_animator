import json
import unittest
from io import BytesIO
from unittest.mock import patch

from local_ai import (
    DEFAULT_OLLAMA_MODEL,
    OLLAMA_CHAT_URL,
    build_movement_plan,
    request_full_exercise_suggestion,
    request_movement_suggestion,
    translate_to_english,
    validate_full_exercise_suggestion,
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

    @patch("local_ai.urlopen")
    def test_requests_and_validates_a_complete_exercise_locally(self, mock_urlopen):
        suggestion = {
            "title": "Pass and Shoot",
            "players": [
                {
                    "id": "R1",
                    "team": "R",
                    "number": 1,
                    "role": "player",
                    "x": 0.2,
                    "y": 0.5,
                    "facing_degrees": 0,
                },
                {
                    "id": "BGK1",
                    "team": "B",
                    "number": 1,
                    "role": "goalkeeper",
                    "x": 0.9,
                    "y": 0.5,
                    "facing_degrees": 180,
                },
            ],
            "actions": [
                {
                    "type": "SHOT",
                    "player": "R1",
                    "receiver": None,
                    "target": [0.95, 0.5],
                    "waypoints": [],
                    "outcome": "GOAL",
                },
            ],
        }
        mock_urlopen.return_value = BytesIO(
            json.dumps({
                "message": {"content": json.dumps(suggestion)},
            }).encode("utf-8")
        )

        result = request_full_exercise_suggestion(
            "Create a simple shooting drill.",
            "right",
        )

        request = mock_urlopen.call_args.args[0]
        request_data = json.loads(request.data.decode("utf-8"))
        self.assertEqual(result["title"], "Pass and Shoot")
        self.assertEqual(result["players"][0]["keyframes"], [
            {"frame": 1, "x": 0.2, "y": 0.5},
        ])
        self.assertEqual(result["players"][1]["id"], "BGK1")
        self.assertEqual(request.full_url, OLLAMA_CHAT_URL)
        self.assertEqual(request_data["model"], DEFAULT_OLLAMA_MODEL)
        self.assertIn("bottom-left", request_data["messages"][0]["content"])
        self.assertIn("Goal placement: right", request_data["messages"][1]["content"])
        self.assertNotIn("Authorization", request.headers)

    def test_full_exercise_validation_rejects_bad_player_and_action_data(self):
        suggestion = {
            "title": "Practice",
            "players": [{
                "id": "R1",
                "team": "R",
                "number": 1,
                "role": "player",
                "x": 0.2,
                "y": 0.5,
                "facing_degrees": 0,
            }],
            "actions": [{
                "type": "RUN",
                "player": "R1",
                "receiver": None,
                "target": [1.2, 0.5],
                "waypoints": [],
                "outcome": "GOAL",
            }],
        }
        with self.assertRaisesRegex(ValueError, "from 0 to 1"):
            validate_full_exercise_suggestion(suggestion)

        suggestion["players"][0]["id"] = "B1"
        with self.assertRaisesRegex(ValueError, "invalid or duplicate ID"):
            validate_full_exercise_suggestion(suggestion)

    @patch("local_ai.urlopen")
    def test_translates_swedish_text_locally_with_the_default_model(self, mock_urlopen):
        mock_urlopen.return_value = BytesIO(
            json.dumps({
                "message": {"content": "Run to the goal."},
            }).encode("utf-8")
        )

        result = translate_to_english("Spring mot målet.")

        request = mock_urlopen.call_args.args[0]
        request_data = json.loads(request.data.decode("utf-8"))
        self.assertEqual(result, "Run to the goal.")
        self.assertEqual(request.full_url, OLLAMA_CHAT_URL)
        self.assertEqual(request_data["model"], DEFAULT_OLLAMA_MODEL)
        self.assertFalse(request_data["think"])
        self.assertIn("only the English translation", request_data["messages"][0]["content"])
        self.assertEqual(request_data["messages"][1]["content"], "Spring mot målet.")

    def test_translation_rejects_empty_text(self):
        with self.assertRaisesRegex(ValueError, "Enter Swedish text"):
            translate_to_english("  ")


if __name__ == "__main__":
    unittest.main()

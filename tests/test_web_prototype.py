import json
import unittest
from pathlib import Path

from Webb.server import _safe_name, validate_exercise


def valid_exercise():
    return {
        "format": "floorball-exercise",
        "exercise_name": "Web practice",
        "video_playback_speed": 0.6,
        "coordinate_system": {
            "rink_width_m": 29.77,
            "rink_height_m": 14.95,
        },
        "players": [
            {
                "id": "R1",
                "team": "R",
                "x": 0.2,
                "y": 0.3,
                "keyframes": [{"frame": 1, "x": 0.2, "y": 0.3}],
            },
            {
                "id": "B1",
                "team": "B",
                "x": 0.8,
                "y": 0.7,
                "keyframes": [{"frame": 1, "x": 0.8, "y": 0.7}],
            },
        ],
        "queues": [{"id": "RQ1", "team": "R", "x": 0.1, "y": 0.1, "player_count": 3}],
        "movements": [
            {
                "order": 1,
                "type": "PASS",
                "player": "R1",
                "receiver": "B1",
                "start_frame": 1,
                "end_frame": 48,
                "points": [[0.2, 0.3], [0.8, 0.7]],
            },
        ],
        "video_text_overlays": [
            {
                "text": "Move into space",
                "quadrant": "top_left",
                "start_frame": 1,
                "end_frame": 48,
            },
        ],
    }


class WebbPrototypeTests(unittest.TestCase):
    def test_valid_web_exercise_matches_the_local_renderer_schema(self):
        validate_exercise(valid_exercise())

    def test_pass_to_an_area_may_have_no_receiver(self):
        exercise = valid_exercise()
        exercise["movements"][0]["receiver"] = None

        validate_exercise(exercise)

    def test_empty_draft_can_be_saved_but_not_rendered(self):
        exercise = valid_exercise()
        exercise["players"] = []
        exercise["queues"] = []
        exercise["movements"] = []

        validate_exercise(exercise, require_players=False)
        with self.assertRaisesRegex(ValueError, "minst en spelare"):
            validate_exercise(exercise)

    def test_exercise_name_must_not_be_empty_or_whitespace(self):
        for name in ("", "   "):
            exercise = valid_exercise()
            exercise["exercise_name"] = name

            with self.subTest(name=name), self.assertRaisesRegex(
                ValueError,
                "Ange ett namn",
            ):
                validate_exercise(exercise)

    def test_goalkeepers_goals_and_equipment_match_the_local_renderer_schema(self):
        exercise = valid_exercise()
        exercise["goal_placement"] = "both"
        exercise["players"].append(
            {
                "id": "RGK1",
                "team": "R",
                "role": "goalkeeper",
                "number": 1,
                "x": 0.13,
                "y": 0.5,
                "keyframes": [{"frame": 1, "x": 0.13, "y": 0.5}],
            }
        )
        exercise["equipment"] = [
            {"type": "BALL", "x": 0.5, "y": 0.5},
            {"type": "CONE", "x": 0.6, "y": 0.5},
        ]

        validate_exercise(exercise)

    def test_small_goals_are_accepted_as_web_equipment(self):
        exercise = valid_exercise()
        exercise["equipment"] = [
            {
                "type": "SMALL_GOAL",
                "x": 0.5,
                "y": 0.5,
                "facing_degrees": 45,
            },
        ]
        exercise["goal_rotations"] = {"left": 15, "right": -20}
        exercise["custom_goals"] = [
            {"x": 0.4, "y": 0.5, "facing_degrees": 90},
        ]

        validate_exercise(exercise)

    def test_goal_rotation_values_must_be_finite_numbers(self):
        exercise = valid_exercise()
        exercise["goal_rotations"] = {"left": True}

        with self.assertRaisesRegex(ValueError, "rotationer för standardmålen"):
            validate_exercise(exercise)

        exercise["goal_rotations"] = {"center": 45}
        with self.assertRaisesRegex(ValueError, "rotationer för standardmålen"):
            validate_exercise(exercise)

    def test_equipment_and_extra_goal_rotation_values_must_be_numeric(self):
        exercise = valid_exercise()
        exercise["equipment"] = [
            {"type": "CONE", "x": 0.5, "y": 0.5, "facing_degrees": True},
        ]
        with self.assertRaisesRegex(ValueError, "ogiltig utrustning"):
            validate_exercise(exercise)

        exercise["equipment"] = []
        exercise["custom_goals"] = [
            {"x": 0.5, "y": 0.5, "facing_degrees": float("inf")},
        ]
        with self.assertRaisesRegex(ValueError, "extra mål"):
            validate_exercise(exercise)

    def test_extra_goals_are_validated_as_canvas_positions(self):
        exercise = valid_exercise()
        exercise["custom_goals"] = [{"x": 0.5, "y": 0.5}]
        validate_exercise(exercise)

        exercise["custom_goals"][0]["x"] = 1.1
        with self.assertRaisesRegex(ValueError, "extra mål"):
            validate_exercise(exercise)

    def test_ball_assignment_at_a_selected_frame_matches_the_local_renderer_schema(self):
        exercise = valid_exercise()
        exercise["balls"] = [
            {"id": "Ball1", "player": "R1", "start_frame": 42},
        ]

        validate_exercise(exercise)

    def test_existing_python_gui_export_can_be_rendered_by_web_backend(self):
        project_root = Path(__file__).resolve().parents[1]
        exercise = json.loads(
            (project_root / "floorball_exercise.json").read_text(encoding="utf-8")
        )

        validate_exercise(exercise)

    def test_invalid_pass_receiver_is_rejected(self):
        exercise = valid_exercise()
        exercise["movements"][0]["receiver"] = "missing"

        with self.assertRaisesRegex(ValueError, "mottagare"):
            validate_exercise(exercise)

    def test_ball_steal_requires_another_existing_player(self):
        exercise = valid_exercise()
        exercise["movements"].append(
            {
                "order": 2,
                "type": "STEAL",
                "player": "R1",
                "target_player": "B1",
                "start_frame": 49,
                "end_frame": 72,
                "points": [[0.2, 0.3], [0.8, 0.7]],
            }
        )
        validate_exercise(exercise)

        exercise["movements"][1]["target_player"] = "missing"
        with self.assertRaisesRegex(ValueError, "bollstöld"):
            validate_exercise(exercise)

    def test_invalid_timeline_overlay_is_rejected(self):
        exercise = valid_exercise()
        exercise["video_text_overlays"][0]["quadrant"] = "center"

        with self.assertRaisesRegex(ValueError, "text"):
            validate_exercise(exercise)

    def test_video_text_overlay_accepts_valid_canvas_coordinates(self):
        exercise = valid_exercise()
        overlay = exercise["video_text_overlays"][0]
        overlay.update({"x": 0.3, "y": 0.8})
        validate_exercise(exercise)

        overlay["x"] = 1.1
        with self.assertRaisesRegex(ValueError, "text"):
            validate_exercise(exercise)

    def test_render_filename_is_safe(self):
        self.assertEqual(_safe_name("../Drill: 1/2"), "___Drill__1_2")


if __name__ == "__main__":
    unittest.main()

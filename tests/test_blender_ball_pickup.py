import ast
from pathlib import Path
import unittest


BLENDER_SCRIPT = Path(__file__).resolve().parents[1] / "apply_sketch_in_blender.py"


def load_ball_pickup_helpers():
    tree = ast.parse(BLENDER_SCRIPT.read_text(encoding="utf-8"))
    helper_names = {
        "infer_ball_assignments",
        "assign_ball_ids",
        "ball_possession_intervals",
        "steal_transfer_frame",
    }
    constant_names = {"BALL_PICKUP", "BALL_TO_SPACE", "BALL_MOVE_TYPES"}
    selected_nodes = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in helper_names:
            selected_nodes.append(node)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in constant_names
            for target in node.targets
        ):
            selected_nodes.append(node)
    namespace = {
        "ball_travel_end": lambda start, end: start + max(
            1, round((end - start) / 2)
        ),
        "ball_move_frames": lambda move: (
            int(move["start_frame"]),
            int(move["end_frame"]),
        ),
    }
    exec(
        compile(
            ast.Module(body=selected_nodes, type_ignores=[]),
            str(BLENDER_SCRIPT),
            "exec",
        ),
        namespace,
    )
    return namespace


class BlenderBallPickupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helpers = load_ball_pickup_helpers()

    def test_pickup_reuses_shot_ball_and_continues_possession(self):
        balls = [{"id": "Ball7", "player": "R1", "start_frame": 1}]
        moves = [
            {
                "order": 1,
                "type": "SHOT",
                "player": "R1",
                "start_frame": 10,
                "end_frame": 20,
                "points": [(0.2, 0.3), (0.8, 0.3)],
            },
            {
                "order": 2,
                "type": "BALL_PICKUP",
                "player": "B1",
                "ball_id": "Ball7",
                "start_frame": 30,
                "end_frame": 31,
                "points": [(0.8, 0.3), (0.8, 0.3)],
            },
            {
                "order": 3,
                "type": "DRIBBLE",
                "player": "B1",
                "start_frame": 31,
                "end_frame": 40,
                "points": [(0.8, 0.3), (0.7, 0.3)],
            },
        ]

        assigned_moves = self.helpers["assign_ball_ids"](balls, moves)
        intervals = self.helpers["ball_possession_intervals"](
            balls[0],
            [
                move for move in assigned_moves
                if move.get("ball_id") == "Ball7"
            ],
            60,
        )

        self.assertEqual(
            [move.get("ball_id") for move in assigned_moves],
            ["Ball7", "Ball7", "Ball7"],
        )
        self.assertEqual(intervals, [("R1", 1, 10), ("B1", 30, 61)])

    def test_inference_preserves_ball_identity_across_a_pickup(self):
        inferred = self.helpers["infer_ball_assignments"]([
            {
                "order": 1,
                "type": "SHOT",
                "player": "R1",
                "start_frame": 10,
                "end_frame": 20,
                "points": [(0.2, 0.3), (0.8, 0.3)],
            },
            {
                "order": 2,
                "type": "BALL_PICKUP",
                "player": "B1",
                "ball_id": "Ball1",
                "start_frame": 30,
                "end_frame": 31,
                "points": [(0.8, 0.3), (0.8, 0.3)],
            },
        ])

        self.assertEqual(
            inferred,
            [{"id": "Ball1", "player": "R1", "start_frame": 10}],
        )

    def test_steal_transfers_possession_halfway_through_its_movement(self):
        balls = [{"id": "Ball1", "player": "B1", "start_frame": 1}]
        moves = [
            {
                "order": 1,
                "type": "STEAL",
                "player": "R1",
                "target_player": "B1",
                "start_frame": 10,
                "end_frame": 20,
                "points": [(0.8, 0.3), (0.2, 0.3)],
            },
            {
                "order": 2,
                "type": "DRIBBLE",
                "player": "R1",
                "start_frame": 14,
                "end_frame": 18,
                "points": [(0.2, 0.3), (0.3, 0.3)],
            },
            {
                "order": 3,
                "type": "DRIBBLE",
                "player": "R1",
                "start_frame": 15,
                "end_frame": 20,
                "points": [(0.2, 0.3), (0.3, 0.3)],
            },
        ]

        assigned_moves = self.helpers["assign_ball_ids"](balls, moves)
        intervals = self.helpers["ball_possession_intervals"](
            balls[0],
            assigned_moves,
            60,
        )

        self.assertEqual(
            [move.get("ball_id") for move in assigned_moves],
            ["Ball1", None, "Ball1"],
        )
        self.assertEqual(intervals, [("B1", 1, 10), ("R1", 15, 61)])

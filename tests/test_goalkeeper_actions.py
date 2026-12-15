import ast
import math
from pathlib import Path
from types import SimpleNamespace
import unittest


BLENDER_SCRIPT = Path(__file__).resolve().parents[1] / "apply_sketch_in_blender.py"


def load_nla_lookup_helpers():
    tree = ast.parse(BLENDER_SCRIPT.read_text(encoding="utf-8"))
    helper_names = {"find_nla_strip", "find_move_nla_strip", "goalie_object"}
    constant_names = {
        "MOVE_NLA_TRACKS",
        "GOALIE_MOVE_NLA_TRACKS",
        "TEMPLATE_ACTION_TRACKS",
    }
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
        "bpy": SimpleNamespace(
            context=SimpleNamespace(
                scene=SimpleNamespace(objects=[]),
            ),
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


def load_motion_action_helper(path_heading=None):
    tree = ast.parse(BLENDER_SCRIPT.read_text(encoding="utf-8"))
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "make_motion_action"
    )

    def unexpected_path_heading(*_args, **_kwargs):
        raise AssertionError("Goalkeeper movement should not recalculate facing.")

    namespace = {
        "bpy": SimpleNamespace(
            data=SimpleNamespace(
                actions=SimpleNamespace(new=lambda _name: object()),
            ),
        ),
        "math": math,
        "world_position": lambda point, _width, _height: tuple(point),
        "interpolate_path": lambda points, fraction: tuple(
            start + (end - start) * fraction
            for start, end in zip(points[0], points[-1])
        ),
        "path_heading": path_heading or unexpected_path_heading,
        "limit_heading_change": lambda _previous, target, _time_scale: target,
        "action_fcurves": lambda *_args: [],
    }
    exec(
        compile(
            ast.Module(body=[function], type_ignores=[]),
            str(BLENDER_SCRIPT),
            "exec",
        ),
        namespace,
    )
    return namespace["make_motion_action"]


class BlenderNlaLookupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helpers = load_nla_lookup_helpers()

    @staticmethod
    def make_object(*track_names):
        tracks = [
            SimpleNamespace(
                name=track_name,
                strips=[
                    SimpleNamespace(name=track_name, action=object()),
                ],
            )
            for track_name in track_names
        ]
        return SimpleNamespace(
            animation_data=SimpleNamespace(nla_tracks=tracks),
        )

    def test_goalkeeper_pass_uses_throw_action(self):
        goalie = self.make_object(
            "PassingStill",
            "Goalie_throw_crouching",
        )

        track, strip = self.helpers["find_move_nla_strip"](
            goalie,
            "PASS",
            goalkeeper=True,
        )

        self.assertEqual(track.name, "Goalie_throw_crouching")
        self.assertEqual(strip.name, "Goalie_throw_crouching")

    def test_goalkeeper_movement_uses_sidewalk_action(self):
        goalie = self.make_object(
            "Running",
            "Goalie_crouch_sidewalk",
        )

        track, strip = self.helpers["find_move_nla_strip"](
            goalie,
            "GOALIE_SIDE_STEP",
            goalkeeper=True,
        )

        self.assertEqual(track.name, "Goalie_crouch_sidewalk")
        self.assertEqual(strip.name, "Goalie_crouch_sidewalk")

    def test_goalkeeper_run_keeps_the_standard_running_action(self):
        goalie = self.make_object(
            "Running",
            "Goalie_crouch_sidewalk",
        )

        track, strip = self.helpers["find_move_nla_strip"](
            goalie,
            "RUN",
            goalkeeper=True,
        )

        self.assertEqual(track.name, "Running")
        self.assertEqual(strip.name, "Running")

    def test_field_player_keeps_existing_pass_action(self):
        player = self.make_object(
            "PassingStill",
            "Goalie_throw_crouching",
        )

        track, _strip = self.helpers["find_move_nla_strip"](player, "PASS")

        self.assertEqual(track.name, "PassingStill")

    def test_goalkeeper_actions_are_muted_as_template_tracks(self):
        self.assertIn(
            "Goalie_throw_crouching",
            self.helpers["TEMPLATE_ACTION_TRACKS"],
        )
        self.assertIn(
            "Goalie_crouch_sidewalk",
            self.helpers["TEMPLATE_ACTION_TRACKS"],
        )

    def test_new_goalkeeper_names_are_preferred_and_legacy_names_still_work(self):
        red_goalie = SimpleNamespace(name="Red_Goalie", type="ARMATURE")
        legacy_red_goalie = SimpleNamespace(name="Legacy_Red_Goalie", type="ARMATURE")
        scene = self.helpers["bpy"].context.scene

        scene.objects = [legacy_red_goalie, red_goalie]
        self.assertIs(self.helpers["goalie_object"]("R"), red_goalie)

        scene.objects = [legacy_red_goalie]
        self.assertIs(self.helpers["goalie_object"]("R"), legacy_red_goalie)

        blue_goalie = SimpleNamespace(name="Blue_Goalie", type="ARMATURE")
        scene.objects = [blue_goalie]
        self.assertIs(self.helpers["goalie_object"]("B"), blue_goalie)

    def test_goalkeeper_motion_action_keeps_the_initial_facing(self):
        class FakeObject:
            def __init__(self):
                self.rotation_euler = SimpleNamespace(z=0.0)
                self.animation_data = SimpleNamespace(action=None)
                self.rotation_keys = []

            def animation_data_create(self):
                pass

            def keyframe_insert(self, data_path, **options):
                if data_path == "rotation_euler":
                    self.rotation_keys.append(
                        (options["frame"], self.rotation_euler.z)
                    )

        goalie = {
            "id": "RGK1",
            "role": "goalkeeper",
            "facing_degrees": 25.0,
            "x": 0.5,
            "y": 0.5,
            "keyframes": [],
        }
        move = {
            "type": "GOALIE_SIDE_STEP",
            "start_frame": 1,
            "end_frame": 10,
            "order": 1,
            "points": [(0.5, 0.2), (0.5, 0.8)],
        }
        obj = FakeObject()

        load_motion_action_helper()(
            obj,
            goalie,
            [move],
            width=100,
            height=50,
            frame_end=12,
        )

        expected_facing = math.radians(25.0) + math.pi / 2
        self.assertTrue(obj.rotation_keys)
        self.assertTrue(
            all(
                math.isclose(facing, expected_facing)
                for _frame, facing in obj.rotation_keys
            )
        )

    def test_goalkeeper_run_still_turns_to_follow_its_path(self):
        class FakeObject:
            def __init__(self):
                self.rotation_euler = SimpleNamespace(z=0.0)
                self.animation_data = SimpleNamespace(action=None)
                self.rotation_keys = []

            def animation_data_create(self):
                pass

            def keyframe_insert(self, data_path, **options):
                if data_path == "rotation_euler":
                    self.rotation_keys.append(
                        (options["frame"], self.rotation_euler.z)
                    )

        goalie = {
            "id": "RGK1",
            "role": "goalkeeper",
            "facing_degrees": 25.0,
            "x": 0.5,
            "y": 0.5,
            "keyframes": [],
        }
        move = {
            "type": "RUN",
            "start_frame": 1,
            "end_frame": 10,
            "order": 1,
            "points": [(0.5, 0.2), (0.5, 0.8)],
        }
        obj = FakeObject()

        load_motion_action_helper(path_heading=lambda *_args, **_kwargs: 0.0)(
            obj,
            goalie,
            [move],
            width=100,
            height=50,
            frame_end=12,
        )

        self.assertTrue(obj.rotation_keys)
        self.assertTrue(math.isclose(obj.rotation_keys[-1][1], 0.0))

    def test_overlapping_slide_and_rotation_keep_the_slide_endpoint_and_rotation(self):
        class FakeObject:
            def __init__(self):
                self.rotation_euler = SimpleNamespace(z=0.0)
                self.animation_data = SimpleNamespace(action=None)
                self.location = (0.0, 0.0)
                self.location_keys = []
                self.rotation_keys = []

            def animation_data_create(self):
                pass

            def keyframe_insert(self, data_path, **options):
                frame = options["frame"]
                if data_path == "location":
                    self.location_keys.append((frame, self.location))
                elif data_path == "rotation_euler":
                    self.rotation_keys.append((frame, self.rotation_euler.z))

        goalie = {
            "id": "RGK1",
            "role": "goalkeeper",
            "facing_degrees": 25.0,
            "x": 0.2,
            "y": 0.3,
            "keyframes": [],
        }
        slide = {
            "type": "GOALIE_SIDE_STEP",
            "start_frame": 1,
            "end_frame": 20,
            "order": 1,
            "points": [(0.2, 0.3), (0.8, 0.3)],
        }
        rotation = {
            "type": "ROTATE",
            "start_frame": 1,
            "end_frame": 10,
            "order": 2,
            "start_facing_degrees": 25.0,
            "rotation_delta_degrees": 90.0,
            "points": [(0.2, 0.3), (0.2, 0.3)],
        }
        obj = FakeObject()

        load_motion_action_helper()(
            obj,
            goalie,
            [slide, rotation],
            width=100,
            height=50,
            frame_end=25,
        )

        expected_facing = math.radians(115.0) + math.pi / 2
        self.assertEqual(obj.location, (0.8, 0.3))
        self.assertIn((26, expected_facing), obj.rotation_keys)
        self.assertNotIn(20, [frame for frame, _facing in obj.rotation_keys])


if __name__ == "__main__":
    unittest.main()

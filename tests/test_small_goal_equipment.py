import ast
import json
import math
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from floorball_sketch import FloorballSketch


class FakeVariable:
    def __init__(self, value=None):
        self.value = value

    def set(self, value):
        self.value = value

    def get(self):
        return self.value


class FakeCanvas:
    def __init__(self):
        self.polygons = []
        self.lines = []

    def create_polygon(self, *coordinates, **options):
        self.polygons.append((coordinates, options))

    def create_line(self, *coordinates, **options):
        self.lines.append((coordinates, options))


class SmallGoalPlacementTests(unittest.TestCase):
    def test_small_goal_tool_places_persistable_equipment(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.mode = "add_equipment_small_goal"
        sketch.equipment = []
        sketch.next_equipment = 3
        sketch.selected_equipment_id = None
        sketch._zoomed_canvas_rect = lambda: (0, 0, 100, 100)
        sketch._to_norm = lambda x, y: (x / 100, y / 100)
        sketch._record_undo = Mock()
        sketch.status_var = FakeVariable()
        sketch._draw = Mock()

        sketch._mouse_down(SimpleNamespace(x=40, y=60))

        self.assertEqual(
            sketch.equipment,
            [{
                "id": "E3",
                "type": "SMALL_GOAL",
                "x": 0.4,
                "y": 0.6,
                "facing_degrees": 0.0,
            }],
        )
        self.assertEqual(sketch.next_equipment, 4)
        self.assertEqual(sketch.status_var.value, "Placed small goal.")
        sketch._record_undo.assert_called_once_with()
        sketch._draw.assert_called_once_with()

    def test_equipment_only_exercise_exports_small_goal_to_json(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = []
        sketch.queues = []
        sketch.equipment = [{
            "id": "E1",
            "type": "SMALL_GOAL",
            "x": 0.4,
            "y": 0.6,
            "facing_degrees": 45.0,
        }]
        sketch.balls = []
        sketch.moves = []
        sketch.background_path = Path("rink.png")
        sketch.goal_placement_var = FakeVariable("None")
        sketch.exercise_name_var = FakeVariable("Practice")
        sketch.exercise_name_swedish_var = FakeVariable("")
        sketch.exercise_name_english_var = FakeVariable("")
        sketch.firestore_exercise_id_var = FakeVariable("")
        sketch.voice_audio_var = FakeVariable("")
        sketch.voice_audio_swedish_var = FakeVariable("")
        sketch.voice_audio_english_var = FakeVariable("")
        sketch.voice_intro_var = FakeVariable("")
        sketch.voice_audio_text_source = ""
        sketch.voice_audio_text_english = ""
        sketch.voice_intro_text_source = ""
        sketch.voice_intro_text_english = ""
        sketch.music_audio_var = FakeVariable("")
        sketch.show_movement_numbers_var = FakeVariable(True)
        sketch._sync_voice_audio_text_source = lambda: None
        sketch._timed_moves = lambda: []
        sketch._ball_move_assignments = lambda: {}
        sketch._mark_exercise_saved = Mock()
        sketch.status_var = Mock()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "practice.json"
            with patch(
                "floorball_sketch.filedialog.asksaveasfilename",
                return_value=str(path),
            ):
                sketch._export()

            saved = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(saved["equipment"], sketch.equipment)
        self.assertEqual(saved["equipment"][0]["type"], "SMALL_GOAL")
        self.assertEqual(saved["equipment"][0]["facing_degrees"], 45.0)
        sketch._mark_exercise_saved.assert_called_once_with()

    def test_small_goal_marker_draws_a_rotated_net_and_opening(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.canvas = FakeCanvas()
        sketch._to_canvas = lambda point: (
            point[0] * 1000,
            500 - point[1] * 500,
        )
        sketch._canvas_scale_factor = lambda _rink_rect=None: 1.0
        item = {
            "x": 0.5,
            "y": 0.5,
            "facing_degrees": 90.0,
        }

        sketch._draw_small_goal_marker(item, (0, 0, 1000, 500))

        self.assertEqual(len(sketch.canvas.polygons), 1)
        self.assertEqual(len(sketch.canvas.lines), 5)
        opening, options = sketch.canvas.lines[-1]
        self.assertEqual(options["fill"], "#cf302a")
        expected_width = 0.5 * (500 * 1.6 / 14.95)
        self.assertAlmostEqual(
            abs(opening[2] - opening[0]),
            expected_width,
        )
        self.assertAlmostEqual(abs(opening[3] - opening[1]), 0.0, places=2)

    def test_selected_small_goal_has_a_rotation_handle(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.canvas = FakeCanvas()
        sketch._to_canvas = lambda point: (
            point[0] * 1000,
            500 - point[1] * 500,
        )
        sketch._canvas_scale_factor = lambda _rink_rect=None: 1.0
        item = {"x": 0.5, "y": 0.5, "facing_degrees": 0.0}

        sketch._draw_small_goal_marker(
            item,
            (0, 0, 1000, 500),
            selected=True,
        )

        self.assertEqual(len(sketch.canvas.lines), 6)
        self.assertIn("arrow", sketch.canvas.lines[-1][1])

    def test_dragging_small_goal_handle_rotates_and_records_undo(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        item = {
            "id": "E1",
            "type": "SMALL_GOAL",
            "x": 0.5,
            "y": 0.5,
            "facing_degrees": 0.0,
        }
        sketch.mode = "select"
        sketch.equipment = [item]
        sketch.players = []
        sketch.queues = []
        sketch.selected_equipment_id = "E1"
        sketch.goal_positions = {"left": (0.1, 0.5), "right": (0.9, 0.5)}
        sketch.goal_rotations = {"left": 0.0, "right": 0.0}
        sketch._placing_player = None
        sketch._placement_start = None
        sketch._zoomed_canvas_rect = lambda: (0, 0, 1000, 500)
        sketch._canvas_scale_factor = lambda _rink_rect=None: 1.0
        sketch._to_canvas = lambda point: (
            point[0] * 1000,
            500 - point[1] * 500,
        )
        sketch._to_norm = lambda x, y: (x / 1000, (500 - y) / 500)
        original_state = {
            "players": [],
            "queues": [],
            "equipment": [item.copy()],
            "goal_positions": sketch.goal_positions.copy(),
            "goal_rotations": sketch.goal_rotations.copy(),
        }
        sketch._capture_undo_state = lambda: original_state
        sketch._record_undo = Mock()
        sketch.status_var = FakeVariable()
        sketch._draw = Mock()

        sketch._mouse_down(SimpleNamespace(x=537, y=250))
        sketch._mouse_drag(SimpleNamespace(x=500, y=214))
        sketch._mouse_up(SimpleNamespace(x=500, y=214))

        self.assertAlmostEqual(item["facing_degrees"], 90.0)
        self.assertEqual(sketch.selected_equipment_id, "E1")
        sketch._record_undo.assert_called_once_with(original_state)


class FakeVector(tuple):
    def __new__(cls, values):
        return super().__new__(cls, values)

    def __add__(self, other):
        return FakeVector(left + right for left, right in zip(self, other))

    def __sub__(self, other):
        return FakeVector(left - right for left, right in zip(self, other))

    def __truediv__(self, divisor):
        return FakeVector(value / divisor for value in self)

    @property
    def length(self):
        return math.sqrt(sum(value * value for value in self))

    def to_track_quat(self, *_args):
        return object()


class BlenderSmallGoalTests(unittest.TestCase):
    def test_small_goal_export_builds_tagged_frame_and_net_parts(self):
        script_path = Path(__file__).resolve().parents[1] / "apply_sketch_in_blender.py"
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        create_equipment = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "create_equipment"
        )

        created_objects = []

        class FakeObject:
            def __init__(self):
                self.data = SimpleNamespace(materials=[])
                self.name = ""
                self.properties = {}

            def __setitem__(self, key, value):
                self.properties[key] = value

        def add_cylinder(**_kwargs):
            obj = FakeObject()
            created_objects.append(obj)
            fake_bpy.context.object = obj

        fake_bpy = SimpleNamespace(
            ops=SimpleNamespace(mesh=SimpleNamespace(
                primitive_cylinder_add=add_cylinder,
            )),
            context=SimpleNamespace(object=None),
        )
        namespace = {
            "bpy": fake_bpy,
            "Vector": FakeVector,
            "math": math,
            "equipment_material": lambda name, _color: name,
            "world_position": lambda point, _width, _height: (
                point[0],
                point[1],
                0.0,
            ),
        }
        exec(
            compile(
                ast.Module(body=[create_equipment], type_ignores=[]),
                str(script_path),
                "exec",
            ),
            namespace,
        )

        namespace["create_equipment"](
            [{
                "type": "SMALL_GOAL",
                "x": 0.5,
                "y": 0.5,
                "facing_degrees": 30,
            }],
            29.77,
            14.95,
        )

        self.assertEqual(len(created_objects), 14)
        self.assertTrue(all(
            obj.name.startswith("Sketch Equipment 1.")
            and obj.properties.get("sketch_generated_equipment") is True
            for obj in created_objects
        ))


if __name__ == "__main__":
    unittest.main()

import unittest
from types import SimpleNamespace

from floorball_sketch import (
    FloorballSketch,
    GOAL_SKETCH_DEPTH_SCALE,
    GOAL_SKETCH_POSITIONS,
    RINK_HEIGHT_M,
    RINK_WIDTH_M,
    STANDARD_GOALKEEPER_POSITIONS,
)


class FakeVariable:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class FakeCanvas:
    def __init__(self):
        self.rectangles = []
        self.polygons = []

    def create_rectangle(self, *coordinates, **_options):
        self.rectangles.append(coordinates)

    def create_polygon(self, *coordinates, **_options):
        self.polygons.append(coordinates)

    def create_line(self, *_coordinates, **_options):
        pass

    def create_oval(self, *_coordinates, **_options):
        pass


class GoalPlacementExportTests(unittest.TestCase):
    def test_selected_goal_placement_is_exported_as_a_stable_value(self):
        for label, value in (
            ("None", "none"),
            ("2 goals (standard)", "both"),
            ("Left goal", "left"),
            ("Right goal", "right"),
        ):
            with self.subTest(label=label):
                sketch = FloorballSketch.__new__(FloorballSketch)
                sketch.goal_placement_var = FakeVariable(label)
                sketch.show_movement_numbers_var = FakeVariable(True)
                sketch.exercise_name_var = FakeVariable("Exercise")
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
                sketch.background_path = SimpleNamespace(name="rink.jpg")
                sketch.players = []
                sketch.queues = []
                sketch.equipment = []
                sketch.balls = []
                sketch._timed_moves = lambda: []
                sketch._ball_move_assignments = lambda: {}

                exercise = sketch._exercise_data()
                self.assertEqual(exercise["goal_placement"], value)
                self.assertEqual(
                    exercise["goal_positions"],
                    {
                        side: list(position)
                        for side, position in GOAL_SKETCH_POSITIONS.items()
                    },
                )
                self.assertEqual(
                    exercise["goal_rotations"],
                    {"left": 0.0, "right": 0.0},
                )


class GoalSketchPreviewTests(unittest.TestCase):
    def test_goal_and_goalkeeper_positions_are_vertically_centered(self):
        self.assertTrue(all(position[1] == 0.5 for position in GOAL_SKETCH_POSITIONS.values()))
        self.assertTrue(
            all(position[1] == 0.5 for position in STANDARD_GOALKEEPER_POSITIONS.values())
        )

    def test_canvas_scale_factor_tracks_a_resized_rink(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._zoomed_canvas_rect = lambda: (0, 0, 700, 350)

        self.assertEqual(sketch._canvas_scale_factor(), 1.0)

        sketch._zoomed_canvas_rect = lambda: (0, 0, 1400, 700)
        self.assertEqual(sketch._canvas_scale_factor(), 2.0)

    def test_goal_selection_draws_the_matching_markers_on_the_rink(self):
        for label, expected_sides in (
            ("None", ()),
            ("2 goals (standard)", ("left", "right")),
            ("Left goal", ("left",)),
            ("Right goal", ("right",)),
        ):
            with self.subTest(label=label):
                sketch = FloorballSketch.__new__(FloorballSketch)
                sketch.goal_placement_var = FakeVariable(label)
                sketch.canvas = FakeCanvas()
                sketch._to_canvas = lambda point: (point[0] * 1000, 500 - point[1] * 500)

                sketch._draw_goal_markers((0, 0, 1000, 500))

                centers = [
                    (
                        (rectangle[0] + rectangle[2]) / 2,
                        (rectangle[1] + rectangle[3]) / 2,
                    )
                    for rectangle in sketch.canvas.rectangles
                ]
                expected_centers = [
                    (
                        position[0] * 1000,
                        500 - position[1] * 500,
                    )
                    for position in (
                        GOAL_SKETCH_POSITIONS[side] for side in expected_sides
                    )
                ]
                self.assertEqual(centers, expected_centers)

    def test_goal_markers_draw_from_the_currently_moved_positions(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.goal_placement_var = FakeVariable("2 goals (standard)")
        sketch.goal_positions = {"left": (0.25, 0.3), "right": (0.75, 0.7)}
        sketch.canvas = FakeCanvas()
        sketch._to_canvas = lambda point: (
            point[0] * 1000,
            500 - point[1] * 500,
        )
        sketch._canvas_scale_factor = lambda _rink_rect=None: 1.0

        sketch._draw_goal_markers((0, 0, 1000, 500))

        centers = [
            (
                (rectangle[0] + rectangle[2]) / 2,
                (rectangle[1] + rectangle[3]) / 2,
            )
            for rectangle in sketch.canvas.rectangles
        ]
        self.assertEqual(centers, [(250, 350), (750, 150)])

    def test_goal_rotation_is_applied_to_the_marker_and_hit_testing(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.goal_placement_var = FakeVariable("Left goal")
        sketch.goal_positions = {"left": (0.25, 0.5), "right": (0.9, 0.5)}
        sketch.goal_rotations = {"left": 45.0, "right": 0.0}
        sketch.selected_goal = "left"
        sketch.canvas = FakeCanvas()
        sketch._zoomed_canvas_rect = lambda: (0, 0, 1000, 500)
        sketch._canvas_scale_factor = lambda _rink_rect=None: 1.0
        sketch._to_canvas = lambda point: (
            point[0] * 1000,
            500 - point[1] * 500,
        )

        sketch._draw_goal_markers((0, 0, 1000, 500))
        x1, y1, x2, y2 = sketch._goal_marker_rect("left", (0, 0, 1000, 500))
        rotated_edge_point = sketch._goal_canvas_point(
            "left",
            (x2, (y1 + y2) / 2),
            (0, 0, 1000, 500),
        )

        self.assertTrue(sketch.canvas.polygons)
        self.assertEqual(sketch._hit_goal(*rotated_edge_point), "left")

    def test_setting_selected_goal_angle_updates_rotation_state(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.goal_placement_var = FakeVariable("Left goal")
        sketch.goal_rotations = {"left": 0.0, "right": 0.0}
        sketch.selected_goal = "left"
        sketch.goal_rotation_var = FakeVariable("45")
        sketch.status_var = FakeVariable("")
        sketch._record_undo = lambda: None
        sketch._draw = lambda: None

        sketch._apply_selected_goal_rotation()

        self.assertEqual(sketch.goal_rotations["left"], 45.0)
        self.assertIn("45°", sketch.status_var.get())

    def test_goal_marker_dimensions_scale_with_the_rink(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.goal_placement_var = FakeVariable("2 goals (standard)")
        sketch.canvas = FakeCanvas()
        dimensions = [700, 350]
        sketch._to_canvas = lambda point: (
            point[0] * dimensions[0],
            dimensions[1] - point[1] * dimensions[1],
        )

        sketch._draw_goal_markers((0, 0, *dimensions))
        small_size = (
            sketch.canvas.rectangles[0][2] - sketch.canvas.rectangles[0][0],
            sketch.canvas.rectangles[0][3] - sketch.canvas.rectangles[0][1],
        )

        dimensions[:] = [1400, 700]
        sketch.canvas.rectangles.clear()
        sketch._draw_goal_markers((0, 0, *dimensions))
        large_size = (
            sketch.canvas.rectangles[0][2] - sketch.canvas.rectangles[0][0],
            sketch.canvas.rectangles[0][3] - sketch.canvas.rectangles[0][1],
        )

        self.assertAlmostEqual(large_size[0], small_size[0] * 2)
        self.assertAlmostEqual(large_size[1], small_size[1] * 2)

    def test_goal_markers_have_reduced_depth_and_full_vertical_span(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.goal_placement_var = FakeVariable("2 goals (standard)")
        sketch.canvas = FakeCanvas()
        sketch._to_canvas = lambda point: (point[0] * 1000, 500 - point[1] * 500)

        sketch._draw_goal_markers((0, 0, 1000, 500))

        goal_depth = sketch.canvas.rectangles[0][2] - sketch.canvas.rectangles[0][0]
        goal_width = sketch.canvas.rectangles[0][3] - sketch.canvas.rectangles[0][1]
        self.assertAlmostEqual(
            goal_depth,
            1000 * 1.15 * GOAL_SKETCH_DEPTH_SCALE / RINK_WIDTH_M,
        )
        self.assertAlmostEqual(
            goal_width,
            500 * 1.6 / RINK_HEIGHT_M,
        )
        self.assertLess(goal_depth, 1000 * 1.15 / RINK_WIDTH_M)


class StandardGoalkeeperPlacementTests(unittest.TestCase):
    def make_sketch(self, players=None):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = players or []
        sketch.next_goalkeeper = {"R": 1, "B": 1}
        sketch.undo_stack = []
        sketch.current_stroke = []
        sketch.status_var = FakeVariable("")
        sketch._current_frame = lambda: 24
        sketch._record_undo = lambda: sketch.undo_stack.append("undo")
        sketch._update_mode_buttons = lambda: None
        sketch._refresh_players = lambda: None
        sketch._draw = lambda: None
        return sketch

    def test_action_adds_both_goalkeepers_at_standard_positions(self):
        sketch = self.make_sketch()

        sketch._place_standard_goalkeepers()

        self.assertEqual(len(sketch.players), 2)
        self.assertEqual(
            {
                player["team"]: (
                    player["x"],
                    player["y"],
                    player["facing_degrees"],
                )
                for player in sketch.players
            },
            STANDARD_GOALKEEPER_POSITIONS,
        )
        self.assertEqual(
            {player["id"] for player in sketch.players},
            {"RGK1", "BGK1"},
        )
        self.assertTrue(all(player["role"] == "goalkeeper" for player in sketch.players))
        self.assertTrue(
            all(player["keyframes"] == [
                {"frame": 24, "x": position[0], "y": position[1]}
            ] for player, position in (
                (player, STANDARD_GOALKEEPER_POSITIONS[player["team"]])
                for player in sketch.players
            ))
        )
        self.assertEqual(sketch.undo_stack, ["undo"])

    def test_action_repositions_existing_goalkeeper_and_adds_missing_team(self):
        red_position = STANDARD_GOALKEEPER_POSITIONS["R"]
        red_goalkeeper = {
            "id": "RGK1",
            "team": "R",
            "number": 1,
            "role": "goalkeeper",
            "x": 0.4,
            "y": 0.4,
            "facing_degrees": 90.0,
            "keyframes": [{"frame": 1, "x": 0.4, "y": 0.4}],
        }
        sketch = self.make_sketch([red_goalkeeper])

        sketch._place_standard_goalkeepers()

        self.assertEqual((red_goalkeeper["x"], red_goalkeeper["y"]), red_position[:2])
        self.assertEqual(
            red_goalkeeper["keyframes"][-1],
            {"frame": 24, "x": red_position[0], "y": red_position[1]},
        )
        self.assertEqual(len(sketch.players), 2)
        self.assertEqual(sketch.players[1]["id"], "BGK1")

if __name__ == "__main__":
    unittest.main()

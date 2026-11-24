from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from PIL import Image

from floorball_sketch import (
    FloorballSketch,
    _crop_generated_image,
    _movement_arrow_orders_completed_by_frame,
    _image_region_bounds,
)


class ImageExportRegionTests(unittest.TestCase):
    def test_full_and_left_half_regions(self):
        self.assertEqual(
            _image_region_bounds({"court_region": "full"}),
            (0.0, 0.0, 1.0, 1.0),
        )
        self.assertEqual(
            _image_region_bounds({"court_region": "left_half"}),
            (0.0, 0.0, 0.5, 1.0),
        )

    def test_quarter_region_supports_all_four_quadrants(self):
        expected = {
            "top_left": (0.0, 0.0, 0.5, 0.5),
            "top_right": (0.5, 0.0, 1.0, 0.5),
            "bottom_left": (0.0, 0.5, 0.5, 1.0),
            "bottom_right": (0.5, 0.5, 1.0, 1.0),
        }
        for quadrant, bounds in expected.items():
            with self.subTest(quadrant=quadrant):
                self.assertEqual(
                    _image_region_bounds({
                        "court_region": "quarter",
                        "court_quadrant": quadrant,
                    }),
                    bounds,
                )

    def test_old_selections_default_to_full_court(self):
        self.assertEqual(_image_region_bounds({}), (0.0, 0.0, 1.0, 1.0))
        self.assertEqual(_image_region_bounds(None), (0.0, 0.0, 1.0, 1.0))

    def test_invalid_quarter_is_rejected(self):
        with self.assertRaises(ValueError):
            _image_region_bounds({
                "court_region": "quarter",
                "court_quadrant": "center",
            })

    def test_quarter_crop_keeps_the_selected_image_region(self):
        with TemporaryDirectory() as directory:
            image_path = Path(directory) / "preview.png"
            image = Image.new("RGB", (8, 8))
            for x in range(8):
                for y in range(8):
                    image.putpixel(
                        (x, y),
                        (255, 0, 0) if x >= 4 and y < 4 else (0, 0, 0),
                    )
            image.save(image_path)

            _crop_generated_image(
                image_path,
                {"court_region": "quarter", "court_quadrant": "top_right"},
            )

            with Image.open(image_path) as cropped:
                self.assertEqual(cropped.size, (4, 4))
                self.assertEqual(cropped.getpixel((0, 0)), (255, 0, 0))

    def test_generated_image_regions_crop_overviews_not_perspectives(self):
        with TemporaryDirectory() as directory:
            output_paths = [
                Path(directory) / filename
                for filename in (
                    "image_1_overview.png",
                    "image_1_perspective.png",
                    "image_2_overview.png",
                    "image_2_perspective.png",
                )
            ]
            for path in output_paths:
                path.touch()
            selections = [
                {"court_region": "left_half"},
                {"court_region": "quarter", "court_quadrant": "top_right"},
            ]
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.root = SimpleNamespace(after=Mock())
            sketch._remove_working_blend_file = Mock()
            sketch._images_render_succeeded = Mock()
            process = Mock()
            process.wait.return_value = 0

            with patch("floorball_sketch._crop_generated_image") as crop_image:
                sketch._finish_generated_images(
                    process,
                    output_paths,
                    Path(directory) / "working.blend",
                    selections,
                )

        self.assertEqual(
            crop_image.call_args_list,
            [
                call(output_paths[0], selections[0]),
                call(output_paths[2], selections[1]),
            ],
        )

    def test_hide_arrows_only_for_movements_completed_by_playhead(self):
        movements = [
            {"order": 1, "type": "RUN", "start_frame": 1, "end_frame": 10},
            {"order": 2, "type": "PASS", "start_frame": 8, "end_frame": 20},
            {"order": 3, "type": "DRIBBLE", "start_frame": 15, "end_frame": 30},
            {"order": 4, "type": "ROTATE", "start_frame": 2, "end_frame": 5},
            {"order": 5, "type": "SHOT", "start_frame": 10, "end_frame": 40},
        ]

        self.assertEqual(
            _movement_arrow_orders_completed_by_frame(movements, 10),
            ({1}, set()),
        )
        self.assertEqual(
            _movement_arrow_orders_completed_by_frame(movements, 20),
            ({1}, {2}),
        )

    def test_timeline_actions_hide_completed_arrows_and_restore_all(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.moves = [
            {"order": 1, "type": "RUN", "end_frame": 10, "show_path": True},
            {"order": 2, "type": "PASS", "end_frame": 20, "show_path": True},
            {"order": 3, "type": "RUN", "end_frame": 30, "show_path": False},
        ]
        sketch.players = [{"show_paths": False}]
        sketch.balls = [{"show_paths": False}]
        sketch._current_frame = lambda: 10
        sketch._record_undo = Mock()
        sketch._draw = Mock()
        sketch._draw_timeline = Mock()
        sketch.status_var = SimpleNamespace(set=Mock())

        sketch._hide_arrows_up_to_playhead()

        self.assertFalse(sketch.moves[0]["show_path"])
        self.assertTrue(sketch.moves[1]["show_path"])
        self.assertFalse(sketch.moves[2]["show_path"])
        sketch._record_undo.assert_called_once()

        sketch._unhide_all_arrows()

        self.assertTrue(all(move["show_path"] for move in sketch.moves))
        self.assertTrue(all(item["show_paths"] for item in sketch.players + sketch.balls))
        self.assertEqual(sketch._record_undo.call_count, 2)


if __name__ == "__main__":
    unittest.main()

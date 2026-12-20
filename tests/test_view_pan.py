import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from floorball_sketch import FloorballSketch


class FakeVariable:
    def __init__(self):
        self.value = None

    def set(self, value):
        self.value = value


class FakeCanvas:
    def __init__(self):
        self.cursors = []

    def configure(self, **kwargs):
        self.cursors.append(kwargs["cursor"])


class ViewPanTests(unittest.TestCase):
    def make_sketch(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.canvas = FakeCanvas()
        sketch.view_pan_x = 0.0
        sketch.view_pan_y = 0.0
        sketch.view_pan_drag = None
        sketch._draw = Mock()
        return sketch

    def test_dragging_pan_shifts_the_view_and_restores_the_cursor(self):
        sketch = self.make_sketch()

        self.assertEqual(
            sketch._pan_start(SimpleNamespace(x=20, y=30)),
            "break",
        )
        self.assertEqual(
            sketch._pan_drag(SimpleNamespace(x=28, y=25)),
            "break",
        )
        sketch._pan_end(SimpleNamespace())

        self.assertEqual((sketch.view_pan_x, sketch.view_pan_y), (8, -5))
        self.assertIsNone(sketch.view_pan_drag)
        self.assertEqual(sketch.canvas.cursors, ["fleur", ""])
        sketch._draw.assert_called_once_with()

    def test_pan_offsets_shift_the_zoomed_rink_rect(self):
        sketch = self.make_sketch()
        sketch._canvas_rect = lambda: (0, 0, 100, 50)
        sketch.view_zoom = 2.0
        sketch.view_pan_x = 12
        sketch.view_pan_y = -4

        self.assertEqual(
            sketch._zoomed_canvas_rect(),
            (-38.0, -29.0, 162.0, 71.0),
        )

    def test_reset_view_clears_pan_and_restores_one_hundred_percent_zoom(self):
        sketch = self.make_sketch()
        sketch.view_pan_x = 18
        sketch.view_pan_y = -9
        sketch.view_zoom = 2.0
        sketch.view_zoom_var = FakeVariable()

        sketch._reset_view()

        self.assertEqual((sketch.view_pan_x, sketch.view_pan_y), (0.0, 0.0))
        self.assertEqual(sketch.view_zoom, 1.0)
        self.assertEqual(sketch.view_zoom_var.value, "100%")
        sketch._draw.assert_called_once_with()

    def test_shift_touchpad_scroll_zooms_without_panning(self):
        sketch = self.make_sketch()
        sketch.view_zoom = 1.0
        sketch.view_zoom_var = FakeVariable()

        result = sketch._pan_mousewheel(
            SimpleNamespace(delta=0, deltaX=0, deltaY=8, state=0x0001)
        )

        self.assertEqual(sketch.view_zoom, 1.08)
        self.assertEqual((sketch.view_pan_x, sketch.view_pan_y), (0.0, 0.0))
        self.assertEqual(result, "break")
        sketch._draw.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()

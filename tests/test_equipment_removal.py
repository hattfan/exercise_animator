import unittest

from floorball_sketch import FloorballSketch


class FakeVariable:
    def __init__(self):
        self.value = ""

    def set(self, value):
        self.value = value


class EquipmentRemovalTests(unittest.TestCase):
    def test_delete_removes_selected_cone_even_with_timeline_selection(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        cone = {"id": "E1", "type": "CONE", "x": 0.5, "y": 0.5}
        movement = {"order": 1}
        sketch.equipment = [cone, {"id": "E2", "type": "CONE"}]
        sketch.selected_equipment_id = "E1"
        sketch.selected_timeline_move = movement
        sketch.selected_timeline_moves = [movement]
        sketch.selected_timeline_label_interval = None
        sketch.selected_timeline_text_overlay = None
        sketch.selected_timeline_pause = None
        sketch.undo_stack = []
        sketch.status_var = FakeVariable()
        sketch._record_undo = lambda: sketch.undo_stack.append("undo")
        sketch._draw = lambda: None

        sketch._delete_selected_or_last_move()

        self.assertEqual([item["id"] for item in sketch.equipment], ["E2"])
        self.assertIsNone(sketch.selected_equipment_id)
        self.assertEqual(sketch.undo_stack, ["undo"])
        self.assertEqual(sketch.status_var.value, "Removed cone.")


if __name__ == "__main__":
    unittest.main()

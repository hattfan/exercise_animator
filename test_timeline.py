import unittest
from types import SimpleNamespace

from floorball_sketch import FloorballSketch


class FakeTimelineCanvas:
    def canvasx(self, value):
        return value

    def canvasy(self, value):
        return value


class FakeVariable:
    def set(self, _value):
        pass


class TimelineSchedulingTests(unittest.TestCase):
    def setUp(self):
        self.sketch = FloorballSketch.__new__(FloorballSketch)
        self.sketch.players = [{"id": "R1"}, {"id": "Coach"}]
        self.sketch.balls = [{"id": "Ball1", "player": "R1", "start_frame": 1}]
        self.sketch.moves = []

    def test_run_continues_after_previous_locomotion_despite_overlapping_pass(self):
        self.sketch.moves = [
            {
                "order": 1, "type": "DRIBBLE", "player": "R1",
                "start_frame": 1, "end_frame": 44,
            },
            {
                "order": 2, "type": "PASS", "player": "R1",
                "receiver": "Coach", "start_frame": 31, "end_frame": 62,
            },
        ]

        self.assertEqual(
            self.sketch._new_move_start_frame(3, "R1", "RUN"),
            45,
        )

    def test_shot_after_incoming_pass_uses_overlapping_run_variant(self):
        self.sketch.moves = [
            {
                "order": 1, "type": "DRIBBLE", "player": "R1",
                "start_frame": 1, "end_frame": 44,
            },
            {
                "order": 2, "type": "RUN", "player": "R1",
                "start_frame": 45, "end_frame": 78,
            },
            {
                "order": 3, "type": "PASS", "player": "Coach",
                "receiver": "R1", "start_frame": 70, "end_frame": 90,
            },
        ]

        shot_start = self.sketch._overlapped_action_start_frame(
            "R1", "SHOT", 4, 90, 20
        )
        shot = {
            "order": 4, "type": "SHOT", "player": "R1",
            "start_frame": shot_start, "end_frame": shot_start + 20,
        }

        self.assertEqual(shot_start, 70)
        self.assertEqual(
            self.sketch._movement_animation_variant(shot, self.sketch.moves),
            "RUN",
        )
        self.sketch._preview_position = lambda _player, frame: (frame / 100, 0.5)
        self.sketch._align_incoming_pass_to_frame("R1", 4, shot_start)
        incoming = self.sketch.moves[2]
        self.assertEqual(
            (incoming["start_frame"], incoming["end_frame"]),
            (60, 80),
        )
        self.assertEqual(
            incoming["start_frame"]
            + round(
                (incoming["end_frame"] - incoming["start_frame"])
                / 2
            ),
            shot_start,
        )
        self.sketch.moves.append(shot)
        player_row = self.sketch._timeline_rows(self.sketch.moves)[0]
        shot_event = next(
            event for event in player_row["events"]
            if event["move"]["type"] == "SHOT"
        )
        run_event = next(
            event for event in player_row["events"]
            if event["move"]["type"] == "RUN"
        )
        self.assertEqual(shot_event["start"], 57)
        self.assertEqual(shot_event["end"], shot["end_frame"])
        self.assertLess(shot_event["start"], run_event["end"])

    def test_running_pass_timeline_keeps_the_same_overlap_as_its_movement(self):
        run = {
            "order": 1, "type": "RUN", "player": "R1",
            "start_frame": 20, "end_frame": 70,
        }
        passing = {
            "order": 2, "type": "PASS", "player": "R1",
            "start_frame": 55, "end_frame": 85,
        }
        self.sketch.moves = [run, passing]

        row = self.sketch._timeline_rows(self.sketch.moves)[0]
        pass_event = next(
            event for event in row["events"]
            if event["move"] is passing
        )

        self.assertEqual((pass_event["start"], pass_event["end"]), (42, 85))

    def test_direct_pass_starts_at_arrival_but_hold_waits(self):
        run = {
            "order": 0, "type": "RUN", "player": "Coach",
            "start_frame": 1, "end_frame": 60,
        }
        incoming = {
            "order": 1, "type": "PASS", "player": "R1",
            "receiver": "Coach", "start_frame": 31, "end_frame": 63,
            "direct_pass": True,
        }
        self.sketch.moves = [run, incoming]
        self.assertEqual(
            self.sketch._new_move_start_frame(2, "Coach", "PASS"),
            47,
        )
        self.assertEqual(
            self.sketch._overlapped_action_start_frame("Coach", "PASS", 2, 63, 20),
            47,
        )

        incoming["direct_pass"] = False
        self.assertEqual(
            self.sketch._new_move_start_frame(2, "Coach", "PASS"),
            63,
        )
        self.assertEqual(
            self.sketch._overlapped_action_start_frame("Coach", "PASS", 2, 63, 20),
            63,
        )

    def test_timeline_groups_players_and_ball_and_uses_ball_travel_time(self):
        self.sketch.moves = [
            {
                "order": 1, "type": "DRIBBLE", "player": "R1",
                "start_frame": 1, "end_frame": 44,
            },
            {
                "order": 2, "type": "PASS", "player": "R1",
                "receiver": "Coach", "start_frame": 31, "end_frame": 63,
            },
            {
                "order": 3, "type": "PASS", "player": "Coach",
                "receiver": "R1", "start_frame": 47, "end_frame": 67,
            },
        ]

        rows = self.sketch._timeline_rows(self.sketch.moves)

        self.assertEqual([row["label"] for row in rows], ["R1", "Ball1", "Coach"])
        ball_pass = next(event for event in rows[1]["events"] if event["move"]["order"] == 2)
        self.assertEqual((ball_pass["start"], ball_pass["end"]), (31, 47))
        r1_events = rows[0]["events"]
        self.assertNotEqual(r1_events[0]["slot"], r1_events[1]["slot"])
        self.assertEqual(
            self.sketch._ball_move_assignments(),
            {1: "Ball1", 2: "Ball1", 3: "Ball1"},
        )

    def test_still_pass_animation_starts_before_pass_and_ball_travel(self):
        move = {
            "order": 1, "type": "PASS", "player": "Coach",
            "receiver": "R1", "start_frame": 70, "end_frame": 88,
        }
        self.sketch.moves = [move]

        coach_row = next(
            row for row in self.sketch._timeline_rows(self.sketch.moves)
            if row["label"] == "Coach"
        )

        receiving = next(
            event for event in coach_row["events"]
            if event.get("label") == "Idle with ball"
        )
        passing = next(
            event for event in coach_row["events"]
            if event["move"] is move and event.get("interactive", True)
        )
        self.assertEqual((receiving["start"], receiving["end"]), (46, 58))
        self.assertEqual((passing["start"], passing["end"]), (58, 88))
        self.assertFalse(receiving["interactive"])

    def test_ball_reaches_receiver_position_at_arrival_frame(self):
        self.sketch.players = [{"id": "R1"}, {"id": "Coach"}]
        self.sketch.moves = [{
            "order": 1, "type": "PASS", "player": "R1",
            "receiver": "Coach", "start_frame": 10, "end_frame": 30,
            "points": [(0.1, 0.1), (0.9, 0.9)],
        }]
        self.sketch._preview_position = lambda _player, frame: (frame / 100, 0.5)

        positions = self.sketch._ball_positions_at_frame(20)

        self.assertEqual(positions, [(0.2, 0.5)])

    def test_locomotion_starts_at_previous_locomotion_endpoint(self):
        endpoint = (0.72, 0.41)
        self.sketch.moves = [
            {
                "order": 1, "type": "RUN", "player": "R1",
                "start_frame": 1, "end_frame": 20,
                "points": [(0.1, 0.1), endpoint],
            },
            {
                "order": 2, "type": "PASS", "player": "R1",
                "receiver": "Coach", "start_frame": 10, "end_frame": 30,
                "points": [(0.1, 0.1), (0.9, 0.9)],
            },
        ]
        self.sketch.order_var = FakeVariable()
        self.sketch.order_var.get = lambda: 3

        self.assertEqual(self.sketch._movement_start_position({"id": "R1"}), endpoint)
        self.sketch.moves.append({
            "order": 2, "type": "PASS", "player": "Coach",
            "receiver": "R1", "start_frame": 21, "end_frame": 35,
            "points": [(0.8, 0.3), (0.32, 0.79)],
        })
        self.sketch.order_var.get = lambda: 3
        path = self.sketch._anchor_locomotion_path(
            [(0.2, 0.2), (0.8, 0.8)], "R1", 3
        )
        self.assertEqual(path[0], (0.32, 0.79))

    def test_running_after_a_pass_starts_at_the_pass_receiver_endpoint(self):
        receive_point = (0.32, 0.79)
        next_running_point = (0.71, 0.38)
        self.sketch.moves = [
            {
                "order": 4, "type": "PASS", "player": "Coach",
                "receiver": "R1", "start_frame": 42, "end_frame": 52,
                "points": [(0.8, 0.3), receive_point],
            },
            {
                "order": 5, "type": "SHOT", "player": "R1",
                "start_frame": 60, "end_frame": 76,
                "points": [receive_point, (0.1, 0.4)],
            },
        ]
        self.sketch.order_var = FakeVariable()
        self.sketch.order_var.get = lambda: 6

        self.assertEqual(
            self.sketch._movement_start_position({"id": "R1"}),
            receive_point,
        )
        self.assertEqual(
            self.sketch._anchor_locomotion_path(
                [next_running_point, (0.6, 0.5)], "R1", 6
            )[0],
            receive_point,
        )

    def test_canvas_zoom_keeps_normalized_positions_aligned(self):
        class FakeCanvas:
            def winfo_width(self):
                return 1000

            def winfo_height(self):
                return 600

        self.sketch.canvas = FakeCanvas()
        self.sketch.background_source = SimpleNamespace(width=2, height=1)
        self.sketch.view_zoom = 2.0
        point = (0.7, 0.3)

        self.assertEqual(
            self.sketch._to_norm(*self.sketch._to_canvas(point)),
            point,
        )
        left, top, right, bottom = self.sketch._zoomed_canvas_rect()
        base_left, base_top, base_right, base_bottom = self.sketch._canvas_rect()
        self.assertEqual(
            (right - left, bottom - top),
            (2 * (base_right - base_left), 2 * (base_bottom - base_top)),
        )

    def test_grouped_timeline_hit_testing_selects_the_clicked_movement(self):
        self.sketch.moves = [
            {
                "order": 1, "type": "RUN", "player": "R1",
                "start_frame": 1, "end_frame": 20,
            },
            {
                "order": 2, "type": "PASS", "player": "Coach",
                "receiver": "R1", "start_frame": 10, "end_frame": 30,
            },
        ]
        rows = self.sketch._timeline_rows(self.sketch.moves)
        top = 30
        for row in rows:
            row["top"] = top
            for event in row["events"]:
                event["left"] = 180 + (event["start"] - 1) * 2
                event["right"] = max(
                    event["left"] + 12,
                    180 + (event["end"] - 1) * 2,
                )
                event["top"] = top + 5 + event["slot"] * 18
                event["bottom"] = event["top"] + 15
            top += row["height"]
        self.sketch.timeline_rows = rows
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_zoom = 2
        self.sketch.selected_timeline_move = None
        self.sketch.timeline_speed_var = FakeVariable()
        self.sketch._capture_undo_state = lambda: {"moves": []}
        self.sketch._draw_timeline = lambda: None

        target = self.sketch.moves[1]
        target_event = rows[-1]["events"][0]
        self.sketch._timeline_mouse_down(SimpleNamespace(
            x=target_event["left"] + 10,
            y=target_event["top"] + 5,
        ))

        self.assertIs(self.sketch.selected_timeline_move, target)
        self.assertIs(self.sketch.timeline_drag["move"], target)


if __name__ == "__main__":
    unittest.main()

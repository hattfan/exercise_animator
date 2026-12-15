import unittest

from floorball_sketch import CONE_LINE_PLAYABLE_BOUNDS, cone_line_positions


class ConeLinePositionTests(unittest.TestCase):
    def test_full_horizontal_line_has_ten_cones_across_the_rink(self):
        positions = cone_line_positions((0.3, 0.4), (0.8, 0.4), 1.0, 10)

        self.assertEqual(len(positions), 10)
        self.assertEqual(positions[0], (0.0, 0.4))
        self.assertEqual(positions[-1], (1.0, 0.4))

    def test_half_vertical_line_has_five_cones_and_stays_inside_the_rink(self):
        positions = cone_line_positions((0.6, 0.8), (0.6, 0.4), 0.5, 5)

        self.assertEqual(len(positions), 5)
        self.assertTrue(all(x == 0.6 for x, _y in positions))
        self.assertAlmostEqual(positions[0][1], 0.8)
        self.assertAlmostEqual(positions[-1][1], 0.3)

    def test_short_drag_does_not_create_a_line(self):
        self.assertEqual(
            cone_line_positions((0.5, 0.5), (0.501, 0.501), 1.0, 10),
            [],
        )

    def test_full_line_stays_inside_the_playable_rink_bounds(self):
        bounds = CONE_LINE_PLAYABLE_BOUNDS
        positions = cone_line_positions(
            (0.5, 0.5),
            (0.5, 1.0),
            1.0,
            10,
            bounds,
        )

        self.assertEqual(len(positions), 10)
        self.assertTrue(all(bounds[0] <= x <= bounds[2] for x, _y in positions))
        self.assertTrue(all(bounds[1] <= y <= bounds[3] for _x, y in positions))
        self.assertAlmostEqual(positions[0][1], bounds[1])
        self.assertAlmostEqual(positions[-1][1], bounds[3])


if __name__ == "__main__":
    unittest.main()

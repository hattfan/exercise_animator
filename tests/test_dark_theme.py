import ctypes
import unittest
from unittest.mock import Mock, patch

from floorball_sketch import FloorballSketch


class DarkThemeTests(unittest.TestCase):
    def test_navigation_and_combobox_dropdowns_use_dark_colors(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.root = Mock()

        with patch("floorball_sketch.ttk.Style") as style_factory:
            sketch._apply_dark_theme()

        style = style_factory.return_value
        menubar_style = next(
            options
            for arguments, options in style.configure.call_args_list
            if arguments[0] == "Menubar.TMenubutton"
        )
        self.assertEqual(menubar_style["background"], "#20242b")

        combobox_map = next(
            options
            for arguments, options in style.map.call_args_list
            if arguments[0] == "TCombobox"
        )
        self.assertIn(("readonly", "#303640"), combobox_map["fieldbackground"])
        self.assertIn(("disabled", "#272c33"), combobox_map["fieldbackground"])
        sketch.root.option_add.assert_any_call("*Listbox.background", "#303640")
        sketch.root.option_add.assert_any_call(
            "*Listbox.selectBackground",
            "#536b88",
        )

    def test_windows_titlebar_uses_dark_attribute_with_legacy_fallback(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.root = Mock()
        sketch.root.winfo_id.return_value = 1234
        user32 = Mock()
        user32.GetAncestor.return_value = 5678
        dwm_api = Mock()
        dwm_api.DwmSetWindowAttribute.side_effect = [-1, 0]

        with patch("floorball_sketch.os.name", "nt"), patch(
            "floorball_sketch.ctypes.WinDLL",
            create=True,
            side_effect=[user32, dwm_api],
        ):
            sketch._apply_dark_titlebar()

        self.assertEqual(
            user32.GetAncestor.call_args.args[0].value,
            1234,
        )
        self.assertEqual(user32.GetAncestor.call_args.args[1], 2)
        self.assertEqual(
            [
                call.args[1]
                for call in dwm_api.DwmSetWindowAttribute.call_args_list
            ],
            [20, 19],
        )
        self.assertEqual(
            dwm_api.DwmSetWindowAttribute.call_args.args[0].value,
            5678,
        )


if __name__ == "__main__":
    unittest.main()

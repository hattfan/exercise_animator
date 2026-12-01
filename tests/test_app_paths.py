import os
import unittest
from pathlib import Path
from unittest.mock import patch

import app_paths


class AppPathTests(unittest.TestCase):
    def test_application_directory_uses_executable_directory_when_frozen(self):
        executable = Path(r"C:\Users\Tester\Programs\ExerciseAnimator\ExerciseAnimator.exe")
        with patch.object(app_paths, "IS_FROZEN", True):
            with patch.object(app_paths.sys, "executable", str(executable)):
                self.assertEqual(
                    app_paths.get_application_directory(),
                    executable.parent,
                )

    def test_application_directory_uses_source_directory_when_not_frozen(self):
        with patch.object(app_paths, "IS_FROZEN", False):
            self.assertEqual(
                app_paths.get_application_directory(),
                app_paths.SOURCE_DIRECTORY,
            )

    def test_source_data_stays_beside_the_source_application(self):
        with patch.object(app_paths, "IS_FROZEN", False):
            self.assertEqual(
                app_paths.get_user_data_directory(),
                app_paths.SOURCE_DIRECTORY,
            )

    def test_frozen_app_data_uses_local_app_data(self):
        with patch.object(app_paths, "IS_FROZEN", True):
            with patch.dict(
                os.environ,
                {"LOCALAPPDATA": r"C:\Users\Tester\AppData\Local"},
            ):
                self.assertEqual(
                    app_paths.get_user_data_directory(),
                    Path(r"C:\Users\Tester\AppData\Local\ExerciseAnimator"),
                )


if __name__ == "__main__":
    unittest.main()

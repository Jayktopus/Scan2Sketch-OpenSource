import os
from pathlib import Path
import unittest

from scan2sketch.platform_paths import cache_root, user_data_root, venv_python


class PlatformPathTests(unittest.TestCase):
    def test_venv_python_matches_the_running_platform_layout(self):
        python = venv_python(Path("root") / ".venv-opencv")
        if os.name == "nt":
            self.assertEqual(python, Path("root/.venv-opencv/Scripts/python.exe"))
        else:
            self.assertEqual(python, Path("root/.venv-opencv/bin/python"))

    def test_cache_root_is_a_per_user_absolute_directory(self):
        root = cache_root()
        self.assertTrue(root.is_absolute())

    def test_user_data_root_is_a_per_user_absolute_directory(self):
        root = user_data_root()
        self.assertTrue(root.is_absolute())


if __name__ == "__main__":
    unittest.main()

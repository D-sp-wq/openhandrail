"""The shell scripts CI runs straight from a checkout keep their executable bit in git."""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def shell_scripts() -> list[tuple[str, str]]:
    listed = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-s", "--", "*.sh"], text=True)
    return [tuple(line.split("\t", 1)) for line in listed.splitlines() if line]


class ShellScripts(unittest.TestCase):
    def test_every_shell_script_is_executable(self):
        not_executable = [path for header, path in shell_scripts() if header.split()[0] != "100755"]
        self.assertEqual(not_executable, [], "git stores these .sh files without the executable bit")

    def test_the_list_is_not_empty(self):
        self.assertTrue(shell_scripts(), "no .sh files found under the repository")


if __name__ == "__main__":
    unittest.main()
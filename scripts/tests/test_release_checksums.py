"""Each release carries SHA256SUMS for the three installers, and the README links it."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / ".github" / "workflows" / "build.yml"
README = ROOT / "README.md"
INSTALLERS = ("OpenHandrail-macOS.dmg", "OpenHandrail-Windows-setup.exe", "OpenHandrail-Linux.deb")


def release_job() -> str:
    text = BUILD.read_text(encoding="utf-8")
    return text[text.index("\n  release:"):]


def download_section() -> str:
    text = README.read_text(encoding="utf-8")
    return text[text.index("## Download"):text.index("\n## ", text.index("## Download") + 1)]


class ReleaseChecksums(unittest.TestCase):
    def test_the_release_job_writes_sha256sums_for_the_three_installers(self):
        job = release_job()
        match = re.search(r"sha256sum ([^\n]+) > SHA256SUMS", job)
        self.assertIsNotNone(match, "release job does not write SHA256SUMS with sha256sum")
        self.assertEqual(match.group(1).split(), list(INSTALLERS))

    def test_sha256sums_is_attached_to_the_release(self):
        job = release_job()
        create = job[job.index("gh release create"):]
        self.assertIn("SHA256SUMS", create)

    def test_the_readme_download_section_links_sha256sums(self):
        text = README.read_text(encoding="utf-8")
        download = text[text.index("## Download"):text.index("\n## ", text.index("## Download") + 1)]
        self.assertIn("https://github.com/openhandrail/openhandrail/releases/latest/download/SHA256SUMS", download)

    def windows_installer(self) -> str:
        match = re.search(r"OpenHandrail_[\d.]+_x64-setup\.exe", download_section())
        self.assertIsNotNone(match, "the Download section does not name the Windows installer")
        return match.group(0)

    def test_the_readme_check_works_with_one_installer_downloaded(self):
        download = download_section()
        installer = self.windows_installer()
        # The release has one installer, so each command checks that file alone.
        self.assertIn(f"sha256sum {installer}", download)
        self.assertIn(f"Get-FileHash {installer} -Algorithm SHA256", download)

    def test_the_readme_gives_a_windows_check(self):
        self.assertIn(f"Get-FileHash {self.windows_installer()} -Algorithm SHA256", download_section())


if __name__ == "__main__":
    unittest.main()

"""Cross-platform driver registry & platform capability matrix tests (ADR 0026)."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from handrail.cli import _build_parser, _doctor_payload, build_driver
from handrail.domain import DriverCapabilities, Observation
from handrail.runtime import platform_driver_matrix
from tests.helpers import new_plane

CROSS_PLATFORM_DRIVERS = {
    "macos-ax": "macOS",
    "macos-input": "macOS",
    "linux-atspi": "Linux",
    "linux-input": "Linux",
}
ALL_DRIVER_IDS = {
    "sandbox",
    "windows-probe",
    "windows-uia",
    "windows-input",
    "macos-ax",
    "macos-input",
    "linux-atspi",
    "linux-input",
}


class BuildDriverPlatformTests(unittest.TestCase):
    def test_cross_platform_drivers_reject_non_target_platform(self) -> None:
        with mock.patch("handrail.cli.platform.system", return_value="Windows"):
            for name, platform_label in CROSS_PLATFORM_DRIVERS.items():
                with self.subTest(driver=name):
                    with self.assertRaises(ValueError) as ctx:
                        build_driver(name)
                    message = str(ctx.exception)
                    self.assertIn(platform_label, message)
                    self.assertIn("仅在", message)
                    self.assertNotIn("未知驱动", message)

    def test_sandbox_still_resolves_as_default_driver(self) -> None:
        self.assertEqual(build_driver("sandbox").capabilities().id, "sandbox")


class DriverChoicesTests(unittest.TestCase):
    def test_driver_choices_accept_cross_platform_names(self) -> None:
        parser = _build_parser()
        for name in CROSS_PLATFORM_DRIVERS:
            with self.subTest(driver=name):
                args = parser.parse_args(["serve", "--driver", name])
                self.assertEqual(args.driver, name)

    def test_default_driver_is_sandbox(self) -> None:
        args = _build_parser().parse_args(["serve"])
        self.assertEqual(args.driver, "sandbox")


class CapabilitiesSerializationTests(unittest.TestCase):
    def test_driver_capabilities_reports_platform_fields(self) -> None:
        caps = DriverCapabilities(
            id="linux-atspi",
            display_name="Linux AT-SPI2 observer",
            platform="linux",
            description="read-only accessibility tree",
            real_input=False,
            perception=("accessibility-tree",),
            actions=(),
            verification="none",
            experimental=True,
            source_driver="linux-atspi",
        )
        data = caps.to_dict()
        self.assertEqual(data["platform"], "linux")
        self.assertFalse(data["real_input"])
        self.assertEqual(data["perception"], ["accessibility-tree"])
        self.assertEqual(data["actions"], [])
        self.assertEqual(data["verification"], "none")
        self.assertTrue(data["experimental"])
        self.assertEqual(data["source_driver"], "linux-atspi")

    def test_driver_capabilities_default_source_driver_is_backward_compatible(self) -> None:
        caps = DriverCapabilities(
            id="sandbox",
            display_name="sandbox",
            platform="all",
            description="deterministic",
            real_input=False,
            perception=(),
            actions=("wait",),
            verification="semantic",
        )
        self.assertEqual(caps.source_driver, "")
        self.assertEqual(caps.to_dict()["source_driver"], "")

    def test_observation_serializes_platform(self) -> None:
        observation = Observation(
            driver_id="macos-ax", platform="darwin", app="Safari", summary="只读观察"
        )
        self.assertEqual(observation.platform, "darwin")
        self.assertEqual(observation.to_untrusted_dict()["platform"], "darwin")


class PlatformDriverMatrixTests(unittest.TestCase):
    def test_matrix_marks_non_windows_cross_drivers_unsupported(self) -> None:
        matrix = platform_driver_matrix("windows")
        self.assertEqual(set(matrix), ALL_DRIVER_IDS)
        for name in ("macos-ax", "macos-input"):
            self.assertFalse(matrix[name]["supported"])
            self.assertFalse(matrix[name]["available"])
            self.assertIn("macOS", str(matrix[name]["reason"]))
        for name in ("linux-atspi", "linux-input"):
            self.assertFalse(matrix[name]["supported"])
            self.assertFalse(matrix[name]["available"])
            self.assertIn("Linux", str(matrix[name]["reason"]))
        self.assertTrue(matrix["sandbox"]["supported"])
        self.assertTrue(matrix["sandbox"]["available"])

    def test_matrix_marks_target_platform_drivers_supported(self) -> None:
        # A matching target is supported. Availability also depends on the host probe.
        with mock.patch("handrail.drivers.macos_ax_driver.macos_ax_supported", return_value=False):
            matrix = platform_driver_matrix("darwin")
        self.assertTrue(matrix["macos-ax"]["supported"])
        self.assertTrue(matrix["macos-input"]["supported"])
        self.assertFalse(matrix["linux-atspi"]["supported"])
        self.assertFalse(matrix["macos-ax"]["available"])
        self.assertTrue(matrix["macos-ax"]["reason"])

        with mock.patch("handrail.drivers.macos_ax_driver.macos_ax_supported", return_value=True):
            entry = platform_driver_matrix("darwin")["macos-ax"]
        self.assertTrue(entry["available"])
        self.assertEqual(entry["reason"], "")


class DoctorAndSystemInfoTests(unittest.TestCase):
    def test_doctor_payload_reports_platform_drivers(self) -> None:
        payload = _doctor_payload(Path("."), Path("."))
        self.assertIn("platform_drivers", payload)
        matrix = payload["platform_drivers"]
        self.assertEqual(set(matrix), ALL_DRIVER_IDS)
        for name, entry in matrix.items():
            with self.subTest(driver=name):
                self.assertIn("supported", entry)
                self.assertIn("available", entry)
                self.assertIn("reason", entry)
                if not entry["supported"]:
                    self.assertTrue(str(entry["reason"]))
        self.assertTrue(matrix["sandbox"]["supported"])

    def test_system_info_reports_platform_drivers(self) -> None:
        plane = new_plane()
        try:
            info = plane.system_info()
        finally:
            plane.shutdown()
            plane.repo.close()
        self.assertIn("platform_drivers", info)
        self.assertEqual(set(info["platform_drivers"]), ALL_DRIVER_IDS)
        self.assertTrue(info["platform_drivers"]["sandbox"]["supported"])


if __name__ == "__main__":
    unittest.main()

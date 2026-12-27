"""Tests for event-driven watch perception (ADR 0016)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from handrail.cli import main
from handrail.domain import AppError
from handrail.privacy_mask import MaskConfig, with_suggestions
from handrail.runtime import ControlPlane
from handrail.server import ServerThread
from handrail.storage import Repository
from handrail.watch import (
    AdaptiveInterval,
    VisionWatchSource,
    WatchEngine,
    WatchFrame,
    WatchService,
    WatchSpec,
    diff_ratio,
    wait_for_change,
)
from tests.helpers import http_request


def _frame(text: str, *, app: str = "notepad.exe", fill: int = 0) -> WatchFrame:
    # 样本网格随 fill 大幅变化，模拟画面主体变化；text 模拟 OCR 结果。
    return WatchFrame(
        app=app, width=100, height=100,
        samples=bytes([fill]) * 1000, text=text,
    )


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeSource:
    def __init__(self, frames: list[WatchFrame]) -> None:
        self.frames = list(frames)
        self.reads = 0

    def next_frame(self) -> WatchFrame:
        if len(self.frames) > 1:
            return self.frames.pop(0)
        return self.frames[0]

    def read_text(self, frame: WatchFrame) -> str:
        self.reads += 1
        return frame.text or ""


def _engine(source, spec=None, **kwargs):
    clock = FakeClock()
    engine = WatchEngine(
        source,
        spec or WatchSpec(success_terms=("完成",), failure_terms=("失败",),
                          timeout_seconds=30),
        clock=clock.time, sleep=clock.sleep, **kwargs,
    )
    return engine, clock


class WatchSpecTests(unittest.TestCase):
    def test_spec_validation(self) -> None:
        with self.assertRaises(AppError):
            WatchSpec()
        with self.assertRaises(AppError):
            WatchSpec(success_terms=("x",), timeout_seconds=0)
        with self.assertRaises(AppError):
            WatchSpec(success_terms=("x",), min_interval_seconds=0.05)
        with self.assertRaises(AppError):
            WatchSpec(success_terms=("x",), min_interval_seconds=2, max_interval_seconds=1)
        spec = WatchSpec(success_terms=(" 完成 ", "完成"), failure_terms="失败")
        self.assertEqual(spec.success_terms, ("完成",))
        self.assertEqual(spec.failure_terms, ("失败",))
        self.assertEqual(spec.timeout_seconds, 600)  # 默认 10 分钟
        self.assertEqual(spec.min_interval_seconds, 0.1)  # 活动期 100ms 一帧
        self.assertEqual(spec.max_interval_seconds, 0.8)  # 空闲退避上限 800ms


class DiffAndBackoffTests(unittest.TestCase):
    def test_diff_ratio_and_threshold_noise(self) -> None:
        base = _frame("运行中", fill=0)
        same = _frame("运行中", fill=0)
        noise = WatchFrame(app="notepad.exe", width=100, height=100,
                           samples=bytes([0]) * 990 + bytes([9]) * 10, text="运行中")
        changed = _frame("完成", fill=7)
        self.assertEqual(diff_ratio(base, same), 0.0)
        self.assertAlmostEqual(diff_ratio(base, noise), 0.01)
        self.assertEqual(diff_ratio(base, changed), 1.0)
        # 噪声帧不触发 OCR、不更新基线；真正变化后才读并命中。
        source = FakeSource([base, noise, noise, changed])
        engine, _ = _engine(source)
        result = engine.run()
        self.assertEqual(result.status, "hit")
        self.assertEqual(result.kind, "success")
        self.assertEqual(result.noise_frames, 2)
        self.assertFalse(result.executed_action)

    def test_adaptive_interval_backoff_and_reset(self) -> None:
        interval = AdaptiveInterval(0.1, 0.8)
        self.assertEqual(interval.current, 0.1)  # 活动档 100ms
        self.assertEqual(interval.on_unchanged(), 0.2)
        self.assertEqual(interval.on_unchanged(), 0.4)
        self.assertEqual(interval.on_unchanged(), 0.8)
        self.assertEqual(interval.on_unchanged(), 0.8)  # 封顶 800ms
        self.assertEqual(interval.on_change(), 0.1)  # 变化立即回 100ms

    def test_active_cadence_is_100ms_while_changing(self) -> None:
        # 画面持续变化时每帧间隔保持 100ms 活动档，不退避。
        frames = [_frame("运行中", fill=i) for i in range(5)] + [_frame("完成", fill=9)]
        engine, clock = _engine(FakeSource(frames))
        result = engine.run()
        self.assertEqual(result.status, "hit")
        self.assertTrue(clock.sleeps)
        self.assertTrue(all(s == 0.1 for s in clock.sleeps), clock.sleeps)

    def test_unchanged_frames_backoff_and_dedupe(self) -> None:
        frame = _frame("运行中")
        source = FakeSource([frame])
        engine, clock = _engine(
            source, WatchSpec(success_terms=("完成",), timeout_seconds=10))
        result = engine.run()
        self.assertEqual(result.status, "timeout")
        self.assertEqual(result.frames_changed, 1)  # 仅首帧，后续哈希去重
        self.assertIn(0.8, clock.sleeps)  # 空闲退避到 800ms 上限
        self.assertEqual(clock.sleeps[0], 0.1)  # 首帧后活动档 100ms


class WatchEngineTests(unittest.TestCase):
    def test_hit_notifies_once_and_never_executes(self) -> None:
        events: list[tuple[str, dict]] = []
        notices: list[dict] = []
        source = FakeSource([_frame("运行中"), _frame("构建失败", fill=3)])
        engine, _ = _engine(
            source,
            audit=lambda event, payload: events.append((event, payload)),
            notify=notices.append,
        )
        result = engine.run()
        self.assertEqual((result.status, result.kind, result.term),
                         ("hit", "failure", "失败"))
        self.assertEqual(len(notices), 1)
        self.assertFalse(notices[0]["executed_action"])
        self.assertFalse(notices[0]["frames_persisted"])
        types = [event for event, _ in events]
        self.assertEqual(types, ["watch.started", "watch.hit"])

    def test_initial_label_must_disappear_then_reappear(self) -> None:
        source = FakeSource([
            _frame("完成", fill=0), _frame("完成", fill=0),
            _frame("运行中", fill=1), _frame("完成", fill=2),
        ])
        engine, _ = _engine(source)
        result = engine.run()
        self.assertEqual(result.status, "hit")
        self.assertGreaterEqual(result.frames_sampled, 4)
        # allow_initial 时首帧即命中。
        source = FakeSource([_frame("完成")])
        engine, _ = _engine(
            source, WatchSpec(success_terms=("完成",), allow_initial=True))
        self.assertEqual(engine.run().status, "hit")

    def test_masked_app_skipped_unread(self) -> None:
        bank = _frame("完成", app="bankclient.exe", fill=5)
        source = FakeSource([bank])
        engine, _ = _engine(
            source,
            WatchSpec(success_terms=("完成",), timeout_seconds=5),
            mask_config=with_suggestions(MaskConfig()),
        )
        result = engine.run()
        self.assertEqual(result.status, "timeout")
        self.assertGreater(result.masked_skips, 0)
        self.assertEqual(result.frames_changed, 0)
        self.assertEqual(source.reads, 0)

    def test_ocr_only_after_change(self) -> None:
        frames = [
            WatchFrame(app="a.exe", width=10, height=10, samples=b"\x00" * 100),
            WatchFrame(app="a.exe", width=10, height=10, samples=b"\x00" * 100),
            WatchFrame(app="a.exe", width=10, height=10, samples=b"\x07" * 100,
                       text="完成"),
        ]
        source = FakeSource(frames)
        engine, _ = _engine(source)
        result = engine.run()
        self.assertEqual(result.status, "hit")
        # 首帧无 text 需 OCR 一次；未变化帧不读；变化帧自带 text 不再读。
        self.assertEqual(source.reads, 1)
        self.assertEqual(result.ocr_reads, 1)

    def test_stop_event_and_source_errors(self) -> None:
        class BrokenSource:
            def next_frame(self):
                raise AppError("CAPTURE_NOT_ALLOWED", "前台应用未获截图授权。", status=403)

            def read_text(self, frame):
                return ""

        engine, _ = _engine(
            BrokenSource(), WatchSpec(success_terms=("完成",), timeout_seconds=5))
        result = engine.run()
        self.assertEqual(result.status, "timeout")
        self.assertGreater(result.errors, 0)
        self.assertEqual(result.last_error, "CAPTURE_NOT_ALLOWED")

        engine, _ = _engine(FakeSource([_frame("运行中")]))
        engine.stop()
        self.assertEqual(engine.run().status, "stopped")

    def test_wait_for_change_primitive(self) -> None:
        source = FakeSource([_frame("运行中"), _frame("运行中"),
                             _frame("弹窗", fill=4)])
        clock = FakeClock()
        result = wait_for_change(
            source, WatchSpec(success_terms=("完成",), timeout_seconds=30),
            clock=clock.time, sleep=clock.sleep,
        )
        self.assertEqual(result.status, "changed")
        self.assertFalse(result.executed_action)
        self.assertEqual(source.reads, 0)  # 变化等待不 OCR、不执行


class VisionSourceMaskTests(unittest.TestCase):
    def test_masked_foreground_never_captured(self) -> None:
        class FakeVision:
            def __init__(self):
                self.captures = 0

            def capture(self, **kwargs):
                self.captures += 1
                return {"app": "bankclient.exe", "width": 10, "height": 10,
                        "jpeg": "", "text": "完成"}

        vision = FakeVision()
        source = VisionWatchSource(vision, with_suggestions(MaskConfig()))
        source._foreground_app = lambda: "bankclient.exe"  # noqa: SLF001
        frame = source.next_frame()
        self.assertTrue(frame.masked)
        self.assertIsNone(frame.samples)
        self.assertEqual(vision.captures, 0)  # deny 应用不截不读
        self.assertEqual(source.read_text(frame), "")
        self.assertEqual(vision.captures, 0)


class WatchServiceAndApiTests(unittest.TestCase):
    def test_service_requires_source_and_stops(self) -> None:
        service = WatchService()
        self.assertFalse(service.status()["enabled"])
        self.assertFalse(service.status()["source_available"])
        with self.assertRaises(AppError) as ctx:
            service.start(WatchSpec(success_terms=("完成",)))
        self.assertEqual(ctx.exception.code, "WATCH_UNAVAILABLE")

    def test_plane_watch_lifecycle_audit_and_emergency_stop(self) -> None:
        repo = Repository(":memory:")
        plane = ControlPlane(repo)
        try:
            self.assertEqual(plane.watch_status()["state"], "idle")
            with self.assertRaises(AppError):
                plane.start_watch(WatchSpec(success_terms=("完成",)))
            # 注入假帧源（真实路径需 --capture-app 显式授权）。
            frames = [_frame("运行中"), _frame("完成", fill=2)]
            plane.watch._source_factory = lambda mask: FakeSource(frames)  # noqa: SLF001
            plane.watch._source_available = lambda: True  # noqa: SLF001
            # 假时钟不适用真实线程：用短间隔规格并等待命中。
            status = plane.start_watch(WatchSpec(
                success_terms=("完成",), timeout_seconds=10,
                min_interval_seconds=0.1, max_interval_seconds=0.1))
            self.assertTrue(status["enabled"])
            import time as _time
            for _ in range(100):
                if plane.watch_status()["state"] == "finished":
                    break
                _time.sleep(0.05)
            finished = plane.watch_status()
            self.assertEqual(finished["last_result"]["status"], "hit")
            self.assertFalse(finished["last_result"]["executed_action"])
            types = [event["type"] for event in repo.list_audit()]
            self.assertIn("watch.started", types)
            self.assertIn("watch.hit", types)
            # 紧急停止联动停止 watch（只停不启）。
            plane.watch._source_factory = lambda mask: FakeSource([_frame("运行中")])  # noqa: SLF001
            plane.start_watch(WatchSpec(success_terms=("完成",), timeout_seconds=60))
            plane.emergency_stop()
            self.assertFalse(plane.watch_status()["enabled"])
        finally:
            plane.shutdown()
            repo.close()

    def test_watch_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plane = ControlPlane(Repository(Path(tmp) / "db.sqlite"))
            server = ServerThread(plane, web_dir=Path(tmp))
            server.start()
            try:
                status, _, payload = http_request(server.port, "GET", "/api/v1/watch")
                self.assertEqual(status, 200)
                self.assertEqual(payload["watch"]["state"], "idle")
                self.assertFalse(payload["watch"]["executes_on_hit"])
                # 未确认不启动。
                status, _, payload = http_request(
                    server.port, "POST", "/api/v1/watch",
                    body={"success_terms": ["完成"]})
                self.assertEqual(status, 422)
                # 无截图授权 fail-closed。
                status, _, payload = http_request(
                    server.port, "POST", "/api/v1/watch",
                    body={"confirm": True, "success_terms": ["完成"],
                          "min_interval_seconds": 0.1, "max_interval_seconds": 0.8})
                self.assertEqual(status, 409)
                self.assertEqual(payload["error"]["code"], "WATCH_UNAVAILABLE")
                status, _, payload = http_request(
                    server.port, "POST", "/api/v1/watch/stop", body={})
                self.assertEqual(status, 200)
                status, _, payload = http_request(server.port, "GET", "/api/v1/system")
                self.assertIn("watch", payload)
            finally:
                server.stop()
                plane.shutdown()
                plane.repo.close()


class WatchCliTests(unittest.TestCase):
    def test_cli_requires_terms_and_capture_app(self) -> None:
        for argv in (["watch"], ["watch", "--success", "完成"],
                     ["watch", "--capture-app", "notepad.exe"]):
            stderr = io.StringIO()
            with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
                code = main(argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("watch", stderr.getvalue())

    def test_doctor_mentions_watch(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(main(["doctor"]), 0)
        self.assertIn("事件驱动 watch：默认关闭", stdout.getvalue())
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(main(["doctor", "--json"]), 0)
        payload = json.loads(stdout.getvalue())
        self.assertFalse(payload["watch"]["enabled"])
        self.assertFalse(payload["watch"]["executes_on_hit"])


if __name__ == "__main__":
    unittest.main()

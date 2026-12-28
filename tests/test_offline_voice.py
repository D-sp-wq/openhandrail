"""Offline PCM ingestion, Vosk adapter and draft-only guarantees (ADR 0019)."""

import base64
import io
import json
import os
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from handrail.cli import main
from handrail.domain import AppError
from handrail.server import ServerThread
from handrail.voice import (
    MAX_PCM_BYTES,
    SAMPLE_RATE,
    TtsService,
    VoiceInputService,
    VoiceSessionController,
    VoskEngine,
)
from tests.helpers import http_request, new_plane


def binding():
    module = Mock()
    decoder = module.KaldiRecognizer.return_value
    decoder.AcceptWaveform.side_effect = [False, True, False]
    decoder.PartialResult.return_value = '{"partial":"not final"}'
    decoder.Result.return_value = '{"text":"open"}'
    decoder.FinalResult.return_value = '{"text":"notepad"}'
    return module


class AdapterTests(unittest.TestCase):
    def test_opt_in_requires_local_directory(self):
        with patch("handrail.voice.importlib.import_module") as load:
            self.assertFalse(VoiceInputService(model=Path(".")).ready)
            self.assertFalse(VoiceInputService(enabled=True).ready)
            self.assertFalse(VoiceInputService(enabled=True, model=Path("not-a-real-model")).ready)
            load.assert_not_called()
            load.side_effect = ImportError("private path")
            info = VoiceInputService(enabled=True, model=Path(".")).status()
            self.assertEqual(info["state"], "engine_unavailable")
            self.assertNotIn("private path", str(info))

    def test_local_model_only_and_no_path_leaks_on_failure(self):
        module = binding()
        with tempfile.TemporaryDirectory() as directory, patch.dict("sys.modules", vosk=module):
            module.Model.side_effect = RuntimeError(directory)
            service = VoiceInputService(enabled=True, model=Path(directory))
            self.assertFalse(service.ready)
            self.assertNotIn(directory, str(service.status()))
            module.Model.assert_called_once_with(model_path=directory)

    def test_stream_reports_partials_and_preserves_completed_segments(self):
        module = binding()
        engine = VoskEngine(module, Path("."), "lite")
        updates = list(engine.stream(bytes(16002), language="en-US"))
        module.KaldiRecognizer.assert_called_once_with(module.Model.return_value, SAMPLE_RATE)
        self.assertEqual([u.final for u in updates], [False, False, False, True])
        self.assertEqual(updates[0].text, "not final")
        self.assertEqual(updates[-1].text, "open notepad")

    def test_timeout_cancel_and_reuse(self):
        module = binding()
        engine = VoskEngine(module, Path("."), "lite")
        with self.assertRaises(AppError) as ctx:
            list(engine.stream(bytes(16), language="zh-CN", timeout=0))
        self.assertEqual(ctx.exception.code, "VOICE_TIMEOUT")
        service = VoiceInputService(enabled=True, engine=engine)
        with self.assertRaises(AppError) as ctx:
            service.transcribe(bytes(16), cancelled=lambda: True)
        self.assertEqual(ctx.exception.code, "VOICE_CANCELLED")
        module.KaldiRecognizer.assert_not_called()
        self.assertEqual(service.transcribe(bytes(16002), language="en-US").text, "open notepad")

    def test_status_and_doctor_probe_same_model(self):
        with patch.dict("sys.modules", vosk=binding()):
            for cmd in (["doctor", "--json", "--voice"], ["voice", "status", "--enable"]):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(cmd + ["--voice-model", ".", "--voice-language", "en-US"]), 0)
                info = json.loads(out.getvalue())
                info = info.get("voice", info)
                self.assertEqual((info["state"], info["engine"], info["language"]), ("ready", "vosk", "en-US"))

    @unittest.skipUnless(os.getenv("OPENHANDRAIL_VOSK_MODEL") and os.getenv("OPENHANDRAIL_VOSK_WAV"),
                         "Requires a local Vosk model and a 16 kHz mono speech sample")
    def test_local_speech_sample(self):
        service = VoiceInputService(enabled=True, model=Path(os.environ["OPENHANDRAIL_VOSK_MODEL"]))
        with wave.open(os.environ["OPENHANDRAIL_VOSK_WAV"], "rb") as source:
            self.assertEqual((source.getnchannels(), source.getsampwidth(), source.getframerate()), (1, 2, 16000))
            self.assertLessEqual(source.getnframes() * 2, MAX_PCM_BYTES)
            self.assertTrue(service.transcribe(source.readframes(source.getnframes())).text)


class VoiceApiTests(unittest.TestCase):
    def setUp(self):
        self.plane = new_plane()
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)
        self.server = ServerThread(self.plane).start()
        self.addCleanup(self.server.stop)
        self.module = binding()

    def enable(self):
        self.plane.voice = VoiceInputService(
            enabled=True, engine=VoskEngine(self.module, Path("."), "lite"), language="en-US",
        )

    def post(self, audio=b"ab", **headers):
        headers.setdefault("Content-Type", "application/octet-stream")
        return http_request(self.server.port, "POST", "/api/v1/voice/transcribe", headers=headers, raw_body=audio)

    def test_disabled_unavailable_and_microphone_permissions(self):
        status, headers, info = http_request(self.server.port, "GET", "/api/v1/voice")
        self.assertEqual(status, 200)
        self.assertEqual(info["voice"]["state"], "disabled")
        self.assertIn("microphone=()", headers["permissions-policy"])
        self.assertEqual(self.post()[0], 403)
        self.plane.voice = VoiceInputService(enabled=True)
        status, headers, _ = self.post()
        self.assertEqual(status, 503)
        self.assertIn("microphone=()", headers["permissions-policy"])
        self.server.server.dictation = True
        self.assertIn("microphone=(self)", self.post()[1]["permissions-policy"])
        self.assertEqual(self.post()[0], 503)

    def test_only_final_draft_and_no_task(self):
        self.enable()
        before = self.plane.repo._conn.total_changes
        self.server.server.quiet = False
        with self.assertLogs("handrail.server", level="INFO") as logs:
            status, headers, result = self.post(b"private-audio-" + bytes(15988))
        self.assertEqual(status, 200)
        self.assertIn("microphone=(self)", headers["permissions-policy"])
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(result["text"], "open notepad")
        self.assertEqual(result["audio_bytes"], 16002)
        self.assertFalse(result["audio_persisted"])
        self.assertNotIn("private-audio", str(logs.output))
        self.assertNotIn(result["text"], str(logs.output))
        self.assertEqual(self.plane.repo._conn.total_changes, before)
        self.assertEqual(self.plane.list_tasks(), [])

    def test_accepts_exact_pcm_limit_and_declines_concurrent_decode(self):
        self.enable()
        decoder = self.module.KaldiRecognizer.return_value
        decoder.AcceptWaveform.side_effect = None
        decoder.AcceptWaveform.return_value = False
        with self.plane.voice._busy:
            self.assertEqual(self.post()[0], 429)
            decoder.AcceptWaveform.assert_not_called()
        status, _, result = self.post(bytes(MAX_PCM_BYTES))
        self.assertEqual(status, 200)
        self.assertEqual(result["audio_bytes"], 960000)
        self.assertEqual(result["text"], "notepad")

    def test_rejects_bad_requests_before_decoding(self):
        self.enable()
        for data, headers, expected in [
            (b"", {}, 422), (b"abc", {}, 422),
            (b"ab", {"Content-Length": str(MAX_PCM_BYTES + 2)}, 413),
            (b"ab", {"Content-Type": "text/plain"}, 415),
            (b"ab", {"Transfer-Encoding": "chunked"}, 400),
            (b"ab", {"Origin": "https://example.org"}, 403),
            (b"ab", {"Sec-Fetch-Site": "cross-site"}, 403),
            (b"ab", {"Host": "example.org"}, 403),
        ]:
            with self.subTest(headers=headers, length=len(data)):
                self.assertEqual(self.post(data, **headers)[0], expected)
        self.module.KaldiRecognizer.assert_not_called()
        self.assertEqual(http_request(self.server.port, "GET", "/api/v1/voice/transcribe")[0], 405)
        self.assertEqual(http_request(self.server.port, "POST", "/api/v1/tasks",
                                      body={"goal": "a" * 65536})[0], 413)

    def test_errors_and_silence_are_safe(self):
        self.enable()
        decoder = self.module.KaldiRecognizer.return_value
        decoder.AcceptWaveform.side_effect = [ValueError("private audio"), False]
        decoder.FinalResult.return_value = '{"text":" "}'
        status, _, data = self.post()
        self.assertEqual(status, 503)
        self.assertNotIn("private audio", str(data))
        self.assertEqual(self.post()[2]["error"]["code"], "VOICE_NO_SPEECH")
        self.assertEqual(self.plane.list_tasks(), [])

class StreamingServiceTests(unittest.TestCase):
    def service(self):
        return VoiceInputService(enabled=True, engine=VoskEngine(binding(), Path("."), "lite"), language="en-US")

    def test_stream_emits_partials_then_final_and_releases_busy(self):
        service = self.service()
        frames = list(service.stream(bytes(16002)))
        self.assertEqual([frame.final for frame in frames], [False, False, False, True])
        self.assertEqual(frames[-1].text, "open notepad")
        self.assertTrue(service._busy.acquire(blocking=False))
        service._busy.release()

    def test_stream_cancel_timeout_empty_and_unavailable(self):
        service = self.service()
        with self.assertRaises(AppError) as cancelled:
            list(service.stream(bytes(16), cancelled=lambda: True))
        self.assertEqual(cancelled.exception.code, "VOICE_CANCELLED")
        with self.assertRaises(AppError) as timed_out:
            list(service.stream(bytes(16), timeout=0))
        self.assertEqual(timed_out.exception.code, "VOICE_TIMEOUT")
        with self.assertRaises(AppError) as empty:
            service.stream(b"")
        self.assertEqual(empty.exception.code, "VOICE_EMPTY_AUDIO")
        with self.assertRaises(AppError) as disabled:
            VoiceInputService(enabled=False).stream(bytes(16))
        self.assertEqual(disabled.exception.code, "VOICE_DISABLED")
        with self.assertRaises(AppError) as unavailable:
            VoiceInputService(enabled=True).stream(bytes(16))
        self.assertEqual(unavailable.exception.code, "VOICE_ENGINE_UNAVAILABLE")

    def test_status_marks_streaming_and_degrades_to_text(self):
        info = VoiceInputService(enabled=True, model=Path("not-a-real-model")).status()
        self.assertTrue(info["streaming"])
        self.assertEqual(info["state"], "engine_unavailable")
        self.assertEqual(info["network"], "never")
        self.assertIn("降级为文字输入", info["hint"])


class TtsServiceTests(unittest.TestCase):
    class FakeEngine:
        name = "fake"

        def __init__(self):
            self.spoken: list[str] = []

        def available(self) -> bool:
            return True

        def speak(self, text: str) -> None:
            self.spoken.append(text)

    def test_default_off_never_speaks(self):
        result = TtsService().announce("任务已完成", "status")
        self.assertFalse(result.spoken)
        self.assertIn("tts_disabled", result.reason)
        self.assertEqual(result.text_length, len("任务已完成"))

    def test_explicit_enable_speaks_non_sensitive_text(self):
        engine = self.FakeEngine()
        service = TtsService(enabled=True, engine=engine)
        result = service.announce("正在等待审批", "status")
        self.assertTrue(result.spoken)
        self.assertEqual(engine.spoken, ["正在等待审批"])
        self.assertTrue(service.status()["available"])

    def test_sensitive_categories_and_text_are_never_read(self):
        engine = self.FakeEngine()
        service = TtsService(enabled=True, engine=engine)
        for category in ("secret", "password", "token", "screen_text", "clipboard", "clipboard_text"):
            with self.subTest(category=category):
                result = service.announce("随便内容", category)
                self.assertFalse(result.spoken)
                self.assertIn("tts_suppressed", result.reason)
        for text in ("api_key: sk-abcdef123456", "password=123456", "Bearer abcdefgh12345"):
            with self.subTest(text=text):
                self.assertFalse(service.announce(text, "status").spoken)
        self.assertEqual(engine.spoken, [])

    def test_missing_engine_degrades_silently(self):
        service = TtsService(enabled=True)
        result = service.announce("任务完成", "status")
        self.assertFalse(result.spoken)
        self.assertIn("tts_unavailable", result.reason)
        self.assertFalse(service.status()["available"])


class InterruptControllerTests(unittest.TestCase):
    def test_interrupt_pauses_and_coerces_source(self):
        seen: list[str] = []

        def pause(by: str) -> str:
            seen.append(by)
            return "task_" + "a" * 16

        controller = VoiceSessionController(pause_active=pause)
        signal = controller.interrupt(by="voice")
        self.assertTrue(signal.paused)
        self.assertEqual(signal.by, "voice")
        self.assertEqual(signal.task_id, "task_" + "a" * 16)
        self.assertEqual(controller.interrupt_count, 1)
        self.assertEqual(controller.interrupt(by="other").by, "voice")
        self.assertEqual(seen, ["voice", "voice"])

    def test_interrupt_without_active_task_keeps_draft(self):
        controller = VoiceSessionController(pause_active=lambda by: None)
        signal = controller.interrupt(by="hotkey")
        self.assertFalse(signal.paused)
        self.assertEqual(signal.status, "idle")
        self.assertIn("草稿保持不变", signal.reason)

    def test_runtime_linkage_requests_pause_on_active_session(self):
        plane = new_plane()
        self.addCleanup(plane.repo.close)

        class FakeSession:
            def __init__(self):
                self.paused = False

            def request_pause(self):
                self.paused = True

        session = FakeSession()
        task_id = "task_" + "b" * 16
        plane._sessions = {task_id: session}
        task = {"id": task_id, "status": "running", "current_step": 0, "version": 1}
        with (
            patch.object(plane.repo, "get_task", return_value=task),
            patch.object(plane, "_persist_locked"),
            patch.object(plane.repo, "append_event") as append_event,
        ):
            signal = plane.voice_session.interrupt(by="hotkey")
        self.assertTrue(signal.paused)
        self.assertEqual(signal.task_id, task_id)
        self.assertTrue(session.paused)
        append_event.assert_called_once_with(task_id, "task.interrupted", {"by": "hotkey", "step_seq": 0})


class VoiceStreamApiTests(unittest.TestCase):
    def setUp(self):
        self.plane = new_plane()
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)
        self.server = ServerThread(self.plane).start()
        self.addCleanup(self.server.stop)
        self.module = binding()

    def enable(self, engine=None):
        self.plane.voice = VoiceInputService(
            enabled=True,
            engine=engine or VoskEngine(self.module, Path("."), "lite"),
            language="en-US",
        )

    def post(self, raw_body, **headers):
        headers.setdefault("Content-Type", "application/octet-stream")
        return http_request(
            self.server.port, "POST", "/api/v1/voice/stream", headers=headers, raw_body=raw_body,
        )

    @staticmethod
    def frames(raw):
        return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]

    def test_octet_stream_emits_ndjson_frames_without_echoing_audio(self):
        self.enable()
        self.server.server.quiet = False
        before = self.plane.repo._conn.total_changes
        with self.assertLogs("handrail.server", level="INFO") as logs:
            status, headers, raw = self.post(b"private-audio-" + bytes(15988))
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-type"].startswith("application/x-ndjson"))
        self.assertIn("microphone=(self)", headers["permissions-policy"])
        self.assertEqual(headers["cache-control"], "no-store")
        frames = self.frames(raw)
        self.assertEqual([frame["final"] for frame in frames], [False, False, False, True])
        self.assertEqual(frames[-1]["text"], "open notepad")
        self.assertNotIn("private-audio", str(logs.output))
        self.assertEqual(self.plane.repo._conn.total_changes, before)
        self.assertEqual(self.plane.list_tasks(), [])

    def test_json_base64_body_is_accepted(self):
        self.enable()
        payload = {"audio": base64.b64encode(bytes(16002)).decode("ascii"), "language": "en-US"}
        status, headers, raw = http_request(
            self.server.port, "POST", "/api/v1/voice/stream", body=payload,
        )
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-type"].startswith("application/x-ndjson"))
        self.assertEqual(self.frames(raw)[-1], {"text": "open notepad", "final": True})

    def test_disabled_and_unavailable_are_explicit(self):
        self.assertEqual(self.post(bytes(16))[0], 403)
        self.assertEqual(self.post(bytes(16))[2]["error"]["code"], "VOICE_DISABLED")
        self.plane.voice = VoiceInputService(enabled=True)
        status, _, data = self.post(bytes(16))
        self.assertEqual(status, 503)
        self.assertEqual(data["error"]["code"], "VOICE_ENGINE_UNAVAILABLE")

    def test_timeout_and_cancel_map_to_stable_codes(self):
        class ErrorEngine:
            name = "boom"
            tier = "lite"

            def __init__(self, code, http_status):
                self.code = code
                self.http_status = http_status

            def available(self):
                return True

            def stream(self, audio, *, language, cancelled=None, timeout=20):
                raise AppError(self.code, "模拟错误", status=self.http_status)
                yield  # pragma: no cover - make it a generator

            def transcribe(self, audio, *, language):
                raise AppError(self.code, "模拟错误", status=self.http_status)

        self.enable(ErrorEngine("VOICE_TIMEOUT", 504))
        status, _, data = self.post(bytes(16))
        self.assertEqual(status, 504)
        self.assertEqual(data["error"]["code"], "VOICE_TIMEOUT")
        self.enable(ErrorEngine("VOICE_CANCELLED", 409))
        status, _, data = self.post(bytes(16))
        self.assertEqual(status, 409)
        self.assertEqual(data["error"]["code"], "VOICE_CANCELLED")

    def test_rejects_bad_stream_requests_before_decoding(self):
        self.enable()
        self.assertEqual(self.post(b"", **{"Content-Type": "application/octet-stream"})[0], 422)
        self.assertEqual(self.post(b"abc")[0], 422)
        self.assertEqual(self.post(b"ab", **{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.post(b"ab", **{"Content-Length": str(MAX_PCM_BYTES + 2)})[0], 413)
        self.assertEqual(http_request(self.server.port, "GET", "/api/v1/voice/stream")[0], 405)
        self.module.KaldiRecognizer.assert_not_called()

    def test_interrupt_endpoint_reports_signal(self):
        status, _, data = http_request(
            self.server.port, "POST", "/api/v1/voice/interrupt", body={"by": "voice"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["pause"]["by"], "voice")
        self.assertFalse(data["pause"]["paused"])
        self.assertIn("草稿保持不变", data["pause"]["reason"])
        self.assertEqual(
            http_request(self.server.port, "POST", "/api/v1/voice/interrupt", body={"by": "x"})[0], 422,
        )


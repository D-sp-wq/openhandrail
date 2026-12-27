"""Offline PCM ingestion, Vosk adapter and draft-only guarantees (ADR 0019)."""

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
from handrail.voice import MAX_PCM_BYTES, SAMPLE_RATE, VoiceInputService, VoskEngine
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

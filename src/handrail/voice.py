"""Offline voice input (default off, ADR 0015 and 0019).

Borrowed product shape (Valen-Team/open-skydive, Apache-2.0): tiered
offline speech packs — a small built-in recognizer plus optional larger
packs — instead of shipping one huge model. Independent implementation;
no competitor code and **no model weights** are bundled or downloaded.

Boundaries:
- Default off. Without an explicitly enabled, locally installed engine the
  service degrades with a clear message; it never falls back to a cloud
  recognizer and never uploads audio.
- Engines are pluggable via the ``SpeechEngine`` protocol; this package
  ships no engine and adds no runtime dependency. Optional engines (for
  example a user-installed sherpa-onnx / whisper.cpp / Vosk binding) plug
  in from outside and carry their own code/model licences, which must be
  checked per model card before redistribution.
- Audio bytes are transcribed in memory only and never persisted; results
  carry text plus metadata, and the text only fills a draft for the user
  to review (it cannot create, approve or execute a task by itself).
"""

from __future__ import annotations

import importlib
import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .domain import AppError

VOICE_SCHEMA = "openhandrail.voice/v1"
VOICE_STREAM_SCHEMA = "openhandrail.voice.stream/v1"
TTS_SCHEMA = "openhandrail.tts/v1"
_MAX_AUDIO_BYTES = 25 * 1024 * 1024
SAMPLE_RATE = 16_000
MAX_PCM_BYTES = 30 * SAMPLE_RATE * 2
# 打断来源固定为语音与热键两种；其它值一律按语音处理，避免任意字符串进入事件。
_INTERRUPT_SOURCES = frozenset({"voice", "hotkey"})
# 永不朗读的敏感类别（密钥/凭据/屏幕正文/剪贴板原文）。
_SENSITIVE_CATEGORIES = frozenset(
    {
        "secret",
        "secrets",
        "credential",
        "credentials",
        "password",
        "passwords",
        "token",
        "tokens",
        "api_key",
        "apikey",
        "key",
        "keys",
        "screen",
        "screen_text",
        "screen_body",
        "clipboard",
        "clipboard_text",
        "clipboard_raw",
        "private",
    }
)
# 即便类别无害，文本中出现密钥/密码/token 形态也一律不朗读。
_SECRET_TEXT_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{6,}|bearer\s+[A-Za-z0-9._\-]{6,}|"
    r"api[_-]?key\s*[:=]|password\s*[:=]|token\s*[:=]|密码\s*[:=]|口令\s*[:=])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VoiceTier:
    id: str
    label: str
    approx_size: str  # 参考量级，未实测；以所选引擎/模型卡为准
    languages: str
    latency: str
    licence_note: str

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "label": self.label,
            "approx_size": self.approx_size,
            "languages": self.languages,
            "latency": self.latency,
            "licence_note": self.licence_note,
        }


# 体积为公开模型常见量级的参考值（未实测）；许可证逐项以引擎代码与模型卡为准，
# 本项目不打包、不下载任何权重。
VOICE_TIERS: tuple[VoiceTier, ...] = (
    VoiceTier(
        id="lite",
        label="轻量（流式小包）",
        approx_size="约 50–150 MB（参考量级，未实测）",
        languages="中文/英文流式",
        latency="低延迟，边说边出字幕",
        licence_note="引擎代码常见 Apache-2.0/MIT；模型权重许可与代码分离，须逐项核模型卡",
    ),
    VoiceTier(
        id="standard",
        label="标准（离线整句）",
        approx_size="约 150–500 MB（参考量级，未实测）",
        languages="中英混合整句识别",
        latency="说完一句后出结果",
        licence_note="引擎代码常见 MIT/Apache-2.0；模型权重许可须逐项核模型卡，不随本项目分发",
    ),
    VoiceTier(
        id="high",
        label="高精度（大模型包）",
        approx_size="约 500 MB–2 GB（参考量级，未实测）",
        languages="多语言、高准确率",
        latency="较高延迟，建议配独立显卡或接受等待",
        licence_note="大模型权重许可差异大（商用/再分发条件各异），启用前必须核模型卡",
    ),
)


@dataclass(frozen=True)
class VoiceResult:
    text: str
    language: str
    engine: str
    tier: str
    audio_bytes: int
    persisted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": VOICE_SCHEMA,
            "text": self.text,
            "language": self.language,
            "engine": self.engine,
            "tier": self.tier,
            "audio_bytes": self.audio_bytes,
            "audio_persisted": self.persisted,
            "note": "识别文本仅填入草稿，提交前请核对；语音本身不能创建/批准/执行任务。",
        }


class SpeechEngine(Protocol):
    """Pluggable local recognizer. Implementations must stay offline."""

    name: str
    tier: str

    def available(self) -> bool:  # pragma: no cover - protocol
        ...

    def transcribe(self, audio: bytes, *, language: str) -> str:  # pragma: no cover
        ...


class NullSpeechEngine:
    """No engine installed: always unavailable, never guesses."""

    name = "none"
    tier = "lite"

    def __init__(self, reason: str = "未安装本地语音识别引擎") -> None:
        self.reason = reason

    def available(self) -> bool:
        return False

    def transcribe(self, audio: bytes, *, language: str) -> str:
        raise AppError(
            "VOICE_ENGINE_UNAVAILABLE",
            "未安装本地语音识别引擎，已降级为文字输入（不联网、不上传音频）。",
            status=503,
        )


@dataclass(frozen=True)
class Transcript:
    """Cumulative text. Only the final update may enter a draft."""

    text: str
    final: bool


@runtime_checkable
class StreamingSpeechEngine(SpeechEngine, Protocol):
    def stream(
        self, audio: bytes, *, language: str, cancelled: Callable[[], bool] | None = None,
        timeout: float = 20,
    ) -> Iterator[Transcript]: ...


class VoskEngine:
    name = "vosk"

    def __init__(self, module: Any, directory: Path, tier: str) -> None:
        self.tier = tier
        self._recognizer = module.KaldiRecognizer
        # Vosk's language/name lookup may download weights. Always supply a path.
        module.SetLogLevel(-1)
        self._model = module.Model(model_path=str(directory))

    def available(self) -> bool:
        return True

    def stream(
        self, audio: bytes, *, language: str, cancelled: Callable[[], bool] | None = None,
        timeout: float = 20,
    ) -> Iterator[Transcript]:
        deadline = time.monotonic() + timeout

        def check() -> None:
            if cancelled and cancelled():
                raise AppError("VOICE_CANCELLED", "已取消语音识别。", status=409)
            if time.monotonic() >= deadline:
                raise AppError("VOICE_TIMEOUT", "本地识别超时，请缩短录音。", status=504)

        def join(parts: list[str]) -> str:
            return ("" if language == "zh-CN" else " ").join(filter(None, parts))

        check()
        decoder = self._recognizer(self._model, SAMPLE_RATE)
        completed: list[str] = []
        # 250 ms of mono PCM16 per cancellation point.
        chunk = SAMPLE_RATE // 2
        for offset in range(0, len(audio), chunk):
            check()
            if decoder.AcceptWaveform(audio[offset:offset + chunk]):
                completed.append(json.loads(decoder.Result())["text"].strip())
                partial = ""
            else:
                partial = json.loads(decoder.PartialResult())["partial"].strip()
            check()
            yield Transcript(join([*completed, partial]), final=False)
        check()
        completed.append(json.loads(decoder.FinalResult())["text"].strip())
        check()
        yield Transcript(join(completed), final=True)

    def transcribe(self, audio: bytes, *, language: str) -> str:
        return next(item.text for item in self.stream(audio, language=language) if item.final)


def load_vosk(directory: Path | None, tier: str) -> SpeechEngine:
    if directory is None:
        return NullSpeechEngine("请用 --voice-model 指定已解压的本地 Vosk 模型目录")
    try:
        if str(directory).startswith(("//", "\\\\")) or not directory.is_dir():
            return NullSpeechEngine("请检查 --voice-model 本地模型目录")
        module = importlib.import_module("vosk")
    except Exception:
        return NullSpeechEngine("无法加载 Vosk，请检查本机 Python 的 vosk 安装")
    try:
        return VoskEngine(module, directory, tier)
    except Exception:
        return NullSpeechEngine("Vosk 模型加载失败，请检查模型目录和版本")


class VoiceInputService:
    """Explicitly-enabled wrapper; adds no collection of its own."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        engine: SpeechEngine | None = None,
        tier: str = "lite",
        model: Path | None = None,
        language: str = "zh-CN",
    ) -> None:
        if tier not in {item.id for item in VOICE_TIERS}:
            raise ValueError(f"未知语音分级：{tier}")
        self.enabled = bool(enabled)
        self.engine = engine or (load_vosk(model, tier) if enabled else NullSpeechEngine())
        self.tier = tier
        self.language = language
        self._busy = threading.Lock()

    @property
    def ready(self) -> bool:
        return self.enabled and self.engine.available()

    def require_ready(self) -> None:
        if not self.ready:
            raise AppError(
                "VOICE_ENGINE_UNAVAILABLE" if self.enabled else "VOICE_DISABLED",
                self.status()["hint"], status=503 if self.enabled else 403,
            )

    def status(self) -> dict[str, Any]:
        available = bool(self.engine.available())
        if not self.enabled:
            state, hint = "disabled", "离线语音默认关闭；启用需显式开关与本地引擎。"
        elif not available:
            state = "engine_unavailable"
            reason = self.engine.reason if isinstance(self.engine, NullSpeechEngine) else "本地引擎不可用"
            hint = f"{reason}。已降级为文字输入。"
        else:
            state, hint = "ready", "本地引擎可用；音频仅在内存识别、不落盘，文本填入草稿待核对。"
        return {
            "schema": VOICE_SCHEMA,
            "enabled": self.enabled,
            "state": state,
            "engine": self.engine.name,
            "language": self.language,
            "engine_available": available,
            "tier": self.tier,
            "tiers": [item.to_dict() for item in VOICE_TIERS],
            "network": "never",
            "audio_persisted": False,
            "streaming": True,
            "hint": hint,
        }

    def transcribe(
        self, audio: bytes, *, language: str | None = None, cancelled: Callable[[], bool] | None = None,
    ) -> VoiceResult:
        self.require_ready()
        if not audio:
            raise AppError("VOICE_EMPTY_AUDIO", "没有收到音频，已降级为文字输入。", status=422)
        if len(audio) > _MAX_AUDIO_BYTES:
            raise AppError("VOICE_AUDIO_TOO_LARGE", "音频超过 25 MB 上限，未识别。", status=413)
        if not self._busy.acquire(blocking=False):
            raise AppError("VOICE_BUSY", "本地识别正在进行，请稍后重试。", status=429)
        language = language or self.language
        try:
            if isinstance(self.engine, StreamingSpeechEngine):
                updates = self.engine.stream(audio, language=language, cancelled=cancelled)
                text = next(item.text for item in updates if item.final)
            else:
                text = self.engine.transcribe(audio, language=language)
        except AppError:
            raise
        except Exception:
            raise AppError("VOICE_FAILED", "本地语音识别失败，请重试或改用文字输入。", status=503) from None
        finally:
            self._busy.release()
        if not text or not text.strip():
            raise AppError("VOICE_NO_SPEECH", "未识别到语音，请重试。", status=422)
        return VoiceResult(
            text=text.strip(),
            language=language,
            engine=self.engine.name,
            tier=self.tier,
            audio_bytes=len(audio),
        )

    def stream(
        self,
        audio: bytes,
        *,
        language: str | None = None,
        cancelled: Callable[[], bool] | None = None,
        timeout: float = 20.0,
    ) -> Iterator[Transcript]:
        """Yield incremental ``Transcript`` frames; audio stays in memory only.

        The busy lock is held for the lifetime of the returned iterator and is
        released when it is exhausted, cancelled or errors.  Cancellation maps
        to ``VOICE_CANCELLED`` and an exceeded deadline to ``VOICE_TIMEOUT``.
        Only the final ``Transcript`` may enter a draft; intermediates are for
        live rendering.
        """
        self.require_ready()
        if not audio:
            raise AppError("VOICE_EMPTY_AUDIO", "没有收到音频，已降级为文字输入。", status=422)
        if len(audio) > _MAX_AUDIO_BYTES:
            raise AppError("VOICE_AUDIO_TOO_LARGE", "音频超过 25 MB 上限，未识别。", status=413)
        if not self._busy.acquire(blocking=False):
            raise AppError("VOICE_BUSY", "本地识别正在进行，请稍后重试。", status=429)
        language = language or self.language

        def frames() -> Iterator[Transcript]:
            try:
                if not isinstance(self.engine, StreamingSpeechEngine):
                    text = self.engine.transcribe(audio, language=language)
                    if not text or not text.strip():
                        raise AppError("VOICE_NO_SPEECH", "未识别到语音，请重试。", status=422)
                    yield Transcript(text.strip(), final=True)
                    return
                yielded_final = False
                for update in self.engine.stream(audio, language=language, cancelled=cancelled, timeout=timeout):
                    if update.final:
                        yielded_final = True
                    yield update
                if not yielded_final:
                    raise AppError("VOICE_NO_SPEECH", "未识别到语音，请重试。", status=422)
            except AppError:
                raise
            except Exception:
                raise AppError("VOICE_FAILED", "本地语音识别失败，请重试或改用文字输入。", status=503) from None
            finally:
                self._busy.release()

        return frames()


# ---------------------------------------------------------------- TTS 播报
class TtsEngine(Protocol):
    """Pluggable local speech synthesizer. Implementations must stay offline."""

    name: str

    def available(self) -> bool:  # pragma: no cover - protocol
        ...

    def speak(self, text: str) -> None:  # pragma: no cover - protocol
        ...


class NullTtsEngine:
    """No synthesizer installed: never speaks, never guesses."""

    name = "none"

    def available(self) -> bool:
        return False

    def speak(self, text: str) -> None:  # pragma: no cover - defensive
        raise RuntimeError("no local tts engine")


@dataclass(frozen=True)
class Announcement:
    """Outcome of one ``TtsService.announce`` call (never carries the text)."""

    spoken: bool
    category: str
    reason: str
    text_length: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TTS_SCHEMA,
            "spoken": self.spoken,
            "category": self.category,
            "reason": self.reason,
            "text_length": self.text_length,
        }


class TtsService:
    """Opt-in local announcements with a hard sensitive-content filter.

    Default off.  Even when explicitly enabled it refuses to read secrets,
    passwords, tokens, screen body text or raw clipboard contents, and it
    degrades silently to text when no local engine is installed.
    """

    def __init__(self, *, enabled: bool = False, engine: TtsEngine | None = None) -> None:
        self.enabled = bool(enabled)
        self.engine: TtsEngine = engine or NullTtsEngine()

    def available(self) -> bool:
        return self.enabled and self.engine.available()

    @staticmethod
    def is_sensitive(text: str, category: str) -> bool:
        if (category or "").strip().lower() in _SENSITIVE_CATEGORIES:
            return True
        return bool(_SECRET_TEXT_RE.search(text or ""))

    def announce(self, text: str, category: str = "status") -> Announcement:
        category = (category or "status").strip().lower() or "status"
        body = (text or "").strip()
        length = len(body)
        if not self.enabled:
            return Announcement(False, category, "tts_disabled：本机播报默认关闭，未朗读。", length)
        if not body:
            return Announcement(False, category, "tts_empty：没有需要朗读的内容。", length)
        if self.is_sensitive(body, category):
            return Announcement(False, category, "tts_suppressed：敏感内容（密钥/密码/token/屏幕正文/剪贴板）不朗读。", length)
        if not self.engine.available():
            return Announcement(False, category, "tts_unavailable：未安装本地 TTS 引擎，已静默降级为文字。", length)
        try:
            self.engine.speak(body)
        except Exception:
            return Announcement(False, category, "tts_failed：本地播报失败，已静默降级为文字。", length)
        return Announcement(True, category, "已本机播报。", length)

    def status(self) -> dict[str, Any]:
        return {
            "schema": TTS_SCHEMA,
            "enabled": self.enabled,
            "available": self.available(),
            "engine": self.engine.name,
            "network": "never",
            "sensitive_filter": True,
            "hint": (
                "本机播报已启用；仅朗读状态与审批结果，敏感内容一律不朗读。"
                if self.enabled
                else "本机播报默认关闭；显式启用后仅朗读非敏感状态。"
            ),
        }


# ------------------------------------------------------------- 可打断会话
@dataclass(frozen=True)
class PauseSignal:
    """Result of a voice/hotkey interrupt: never creates, approves or executes."""

    by: str
    paused: bool
    task_id: str | None
    status: str
    reason: str
    at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "by": self.by,
            "paused": self.paused,
            "task_id": self.task_id,
            "status": self.status,
            "reason": self.reason,
            "at": self.at,
        }


class VoiceSessionController:
    """Interrupt coordinator: pauses/stops the running task before any reply.

    ``interrupt`` has priority over model output — it calls ``pause_active``
    synchronously so the running ``_TaskSession`` observes the pause before
    the next model step.  It never starts, approves or submits a task; it only
    requests a pause and leaves the draft for the user to correct.
    """

    def __init__(self, *, pause_active: Callable[[str], str | None] | None = None) -> None:
        self._pause_active = pause_active
        self._lock = threading.Lock()
        self._count = 0
        self._last: PauseSignal | None = None

    @property
    def interrupt_count(self) -> int:
        with self._lock:
            return self._count

    def last_signal(self) -> PauseSignal | None:
        with self._lock:
            return self._last

    def interrupt(self, by: str = "voice") -> PauseSignal:
        source = by if by in _INTERRUPT_SOURCES else "voice"
        with self._lock:
            self._count += 1
        task_id: str | None = None
        if self._pause_active is not None:
            try:
                task_id = self._pause_active(source)
            except AppError:
                task_id = None
        paused = task_id is not None
        signal = PauseSignal(
            by=source,
            paused=paused,
            task_id=task_id,
            status="paused" if paused else "idle",
            reason=(
                "已立即暂停当前任务，可改口后重新核对提交。"
                if paused
                else "当前没有可打断的执行中任务；已允许改口，草稿保持不变。"
            ),
            at=datetime.now(timezone.utc).isoformat(),
        )
        with self._lock:
            self._last = signal
        return signal

    def status(self) -> dict[str, Any]:
        with self._lock:
            last = self._last.to_dict() if self._last else None
            count = self._count
        return {
            "schema": VOICE_STREAM_SCHEMA,
            "interrupt_priority": "above_model_output",
            "interrupt_count": count,
            "last": last,
            "hint": "语音/热键打断优先于模型输出；立即暂停并允许改口，草稿不会自动提交。",
        }


def describe_voice(enabled: bool = False) -> dict[str, Any]:
    return VoiceInputService(enabled=enabled).status()

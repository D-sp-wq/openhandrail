"""Event-driven low-frequency perception: ``watch`` (ADR 0016, preview).

Borrowed principles (independent implementation, no competitor code reused):
- Valen-Team/open-skydive (Apache-2.0) ``/watch`` region text alerts and
  adaptive frame sampling: user-declared success/failure labels, local OCR
  only on changed regions, one-shot notification, timeout, never runs a
  follow-up action; activity-fast / idle-backoff sampling with digest
  de-duplication and a pixel-diff threshold that tolerates cursor/clock noise.
- ThinkFlowLab/openSkydive (Apache-2.0) ``region_change``: compare a hash of
  the observed region against the expected state instead of streaming frames
  to a model.

This is deliberately *not* real-time video monitoring: no continuous stream
is fed to any model, frames never persist (only hashes and hit metadata are
kept), privacy masking applies for the whole watch (masked apps are neither
captured nor read), and a hit only notifies — it never executes an action or
starts a task. Default off: a watch exists only after explicit user opt-in
(``handrail watch --capture-app ...`` or the console start button).
"""

from __future__ import annotations

import base64
import hashlib
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from .domain import AppError, isoformat
from .privacy_mask import MaskConfig

WATCH_SCHEMA = "openhandrail.watch/v1"
DEFAULT_TIMEOUT_SECONDS = 600.0  # 10 分钟，与借鉴范式一致
MAX_TIMEOUT_SECONDS = 3600.0
MIN_INTERVAL_SECONDS = 0.1  # 活动期 100ms 一帧（用户明确要求，借鉴 Valen 自适应截帧）
DEFAULT_MAX_INTERVAL_SECONDS = 0.8  # 空闲退避上限默认 800ms
MAX_INTERVAL_SECONDS = 2.0  # 退避上限可调至 2s
DEFAULT_DIFF_THRESHOLD = 0.03  # 3%，借鉴 Valen 主体变化阈值 3%–5% 下限
_MAX_TERMS = 16
_MAX_TERM_CHARS = 64


@dataclass(frozen=True)
class WatchSpec:
    """User-declared watch: labels to look for and sampling bounds."""

    success_terms: tuple[str, ...] = ()
    failure_terms: tuple[str, ...] = ()
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    min_interval_seconds: float = MIN_INTERVAL_SECONDS
    max_interval_seconds: float = DEFAULT_MAX_INTERVAL_SECONDS
    diff_threshold: float = DEFAULT_DIFF_THRESHOLD
    # 标签启动时已可见默认不命中（须先消失再出现，防误报）；显式放行才命中。
    allow_initial: bool = False

    def __post_init__(self) -> None:
        success = _clean_terms(self.success_terms)
        failure = _clean_terms(self.failure_terms)
        object.__setattr__(self, "success_terms", success)
        object.__setattr__(self, "failure_terms", failure)
        if not success and not failure:
            raise AppError(
                "INVALID_WATCH_SPEC",
                "watch 至少需要一个成功词或失败词（用户声明的事件标签）。",
                status=422,
            )
        if not 0 < float(self.timeout_seconds) <= MAX_TIMEOUT_SECONDS:
            raise AppError(
                "INVALID_WATCH_SPEC",
                f"watch 超时须在 (0, {MAX_TIMEOUT_SECONDS:g}] 秒内。",
                status=422,
            )
        if not MIN_INTERVAL_SECONDS <= float(self.min_interval_seconds) <= MAX_INTERVAL_SECONDS:
            raise AppError(
                "INVALID_WATCH_SPEC",
                f"watch 最小截帧间隔须在 [{MIN_INTERVAL_SECONDS:g}, {MAX_INTERVAL_SECONDS:g}] 秒内。",
                status=422,
            )
        if not float(self.min_interval_seconds) <= float(self.max_interval_seconds) <= MAX_INTERVAL_SECONDS:
            raise AppError(
                "INVALID_WATCH_SPEC",
                "watch 最大截帧间隔须不小于最小间隔且不超过 "
                f"{MAX_INTERVAL_SECONDS:g} 秒。",
                status=422,
            )
        if not 0 < float(self.diff_threshold) < 1:
            raise AppError(
                "INVALID_WATCH_SPEC", "watch 差分阈值须在 (0, 1) 内。", status=422
            )

    def describe(self) -> dict[str, Any]:
        return {
            "success_terms": list(self.success_terms),
            "failure_terms": list(self.failure_terms),
            "timeout_seconds": float(self.timeout_seconds),
            "min_interval_seconds": float(self.min_interval_seconds),
            "max_interval_seconds": float(self.max_interval_seconds),
            "diff_threshold": float(self.diff_threshold),
            "allow_initial": bool(self.allow_initial),
        }


def _clean_terms(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        raw = [raw]
    terms: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise AppError("INVALID_WATCH_SPEC", "watch 标签必须是字符串。", status=422)
        term = item.strip()
        if not term:
            continue
        if len(term) > _MAX_TERM_CHARS:
            raise AppError(
                "INVALID_WATCH_SPEC",
                f"watch 标签最长 {_MAX_TERM_CHARS} 字符。",
                status=422,
            )
        key = term.lower()
        if key in seen:
            continue
        seen.add(key)
        terms.append(term)
    if len(terms) > _MAX_TERMS:
        raise AppError(
            "INVALID_WATCH_SPEC", f"watch 每类标签最多 {_MAX_TERMS} 个。", status=422
        )
    return tuple(terms)


@dataclass(frozen=True)
class WatchFrame:
    """One sampled frame, in memory only. ``samples`` never persists.

    ``samples`` is the byte grid used for digest/diff: decoded pixels when a
    source provides them, otherwise the encoded image bytes (the Windows
    capture helper returns a scaled JPEG; diffing encoded bytes is an
    approximation of pixel diff and is labelled as such in the docs).
    ``text`` is OCR text when the source already read it; otherwise the
    engine asks the source to read text only after a change is detected.
    ``masked`` frames carry no samples/text at all: the source refused to
    capture a masked app.
    """

    app: str = ""
    width: int = 0
    height: int = 0
    samples: bytes | None = None
    text: str | None = None
    masked: bool = False

    @property
    def digest(self) -> str:
        payload = self.samples if self.samples is not None else (self.text or "").encode()
        return hashlib.sha256(payload).hexdigest()


class WatchSource(Protocol):
    """Frame provider. Implementations must honour masking before capture."""

    def next_frame(self) -> WatchFrame:  # pragma: no cover - protocol
        ...

    def read_text(self, frame: WatchFrame) -> str:  # pragma: no cover - protocol
        ...


def diff_ratio(previous: WatchFrame, current: WatchFrame) -> float | None:
    """Changed-byte ratio in [0, 1]; ``None`` when not comparable.

    Identical digests are 0. Different geometry is a full change. Without
    sample grids on both sides the ratio is unknown (``None``) and callers
    treat a digest change as a change (fail towards reading, never towards
    executing — a hit still only notifies).
    """

    if previous.digest == current.digest:
        return 0.0
    if (previous.width, previous.height) != (current.width, current.height):
        if previous.width and current.width:
            return 1.0
    a, b = previous.samples, current.samples
    if a is None or b is None:
        return None
    length = max(len(a), len(b))
    if length == 0:
        return 0.0
    differing = abs(len(a) - len(b))
    differing += sum(1 for x, y in zip(a, b) if x != y)
    return differing / length


class AdaptiveInterval:
    """Activity-fast / idle-backoff sampling interval (seconds)."""

    def __init__(self, minimum: float, maximum: float) -> None:
        self.minimum = float(minimum)
        self.maximum = float(maximum)
        self.current = float(minimum)

    def on_change(self) -> float:
        self.current = self.minimum
        return self.current

    def on_unchanged(self) -> float:
        self.current = min(self.maximum, self.current * 2)
        return self.current


@dataclass
class WatchResult:
    status: str  # hit | timeout | stopped | changed (wait_for_change)
    kind: str | None = None  # success | failure
    term: str | None = None
    app: str = ""
    frames_sampled: int = 0
    frames_changed: int = 0
    ocr_reads: int = 0
    masked_skips: int = 0
    noise_frames: int = 0
    errors: int = 0
    last_error: str | None = None
    last_digest: str | None = None
    started_at: str = field(default_factory=isoformat)
    finished_at: str | None = None
    # 命中只通知：恒为 False，写进结果与审计以便核查。
    executed_action: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": WATCH_SCHEMA,
            "status": self.status,
            "kind": self.kind,
            "term": self.term,
            "app": self.app,
            "frames_sampled": self.frames_sampled,
            "frames_changed": self.frames_changed,
            "ocr_reads": self.ocr_reads,
            "masked_skips": self.masked_skips,
            "noise_frames": self.noise_frames,
            "errors": self.errors,
            "last_error": self.last_error,
            "last_digest": self.last_digest,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "executed_action": self.executed_action,
            "frames_persisted": False,
            "note": "watch 命中只通知，不执行任何动作、不触发后续任务（ADR 0016）。",
        }


AuditFn = Callable[[str, dict[str, Any]], Any]
NotifyFn = Callable[[dict[str, Any]], Any]


class WatchEngine:
    """Sampling loop: hash de-dupe → diff threshold → OCR → label match.

    Pure orchestration over an injected source/clock/sleep so tests drive it
    with fake frames. Masking is re-checked here even though sources must
    refuse masked capture: a non-allow frame is discarded unread.
    """

    def __init__(
        self,
        source: WatchSource,
        spec: WatchSpec,
        *,
        mask_config: MaskConfig | None = None,
        audit: AuditFn | None = None,
        notify: NotifyFn | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.source = source
        self.spec = spec
        self.mask_config = mask_config or MaskConfig()
        self.audit = audit
        self.notify = notify
        self.clock = clock
        self.sleep = sleep
        self.stop_event = stop_event or threading.Event()

    def stop(self) -> None:
        self.stop_event.set()

    def _audit(self, event: str, payload: dict[str, Any]) -> None:
        if self.audit is not None:
            try:
                self.audit(event, payload)
            except Exception:
                pass  # 审计失败不改变 watch 语义（只通知、不执行）

    def run(self) -> WatchResult:
        return self._loop(mode="watch")

    def wait_for_change(self, *, timeout_seconds: float | None = None) -> WatchResult:
        """Pipeline primitive (reserved): wait until the region changes.

        Returns ``status="changed"`` on the first above-threshold change.
        Not wired into automatic execution in this version: callers may only
        use it to decide when to re-observe/verify, approvals unchanged.
        """

        return self._loop(mode="change", timeout_seconds=timeout_seconds)

    def _loop(self, *, mode: str, timeout_seconds: float | None = None) -> WatchResult:
        spec = self.spec
        timeout = float(timeout_seconds if timeout_seconds is not None else spec.timeout_seconds)
        result = WatchResult(status="timeout")
        interval = AdaptiveInterval(spec.min_interval_seconds, spec.max_interval_seconds)
        deadline = self.clock() + timeout
        baseline: WatchFrame | None = None
        # 启动时已可见的标签先解除武装，消失后再出现才命中（防误报）。
        disarmed: set[str] = set()
        first_read = True
        audited_masked_apps: set[str] = set()
        self._audit("watch.started", {"mode": mode, "spec": spec.describe()})
        while True:
            if self.stop_event.is_set():
                result.status = "stopped"
                break
            if self.clock() >= deadline:
                result.status = "timeout"
                break
            try:
                frame = self.source.next_frame()
            except Exception as exc:  # 前台非授权应用/窗口切换等：等待而非猜测
                result.errors += 1
                result.last_error = _error_label(exc)
                self._sleep(interval.on_unchanged(), deadline)
                continue
            result.frames_sampled += 1
            result.app = frame.app or result.app
            decision = self.mask_config.decision_detail(frame.app)["decision"]
            if frame.masked or decision != "allow":
                # 遮罩全程生效：不读样本、不 OCR、不更新基线。
                result.masked_skips += 1
                if frame.app not in audited_masked_apps:
                    audited_masked_apps.add(frame.app)
                    self._audit(
                        "watch.masked_skip",
                        {"app": frame.app, "decision": decision if not frame.masked else "masked"},
                    )
                self._sleep(interval.on_unchanged(), deadline)
                continue
            result.last_digest = frame.digest
            if baseline is not None and frame.digest == baseline.digest:
                self._sleep(interval.on_unchanged(), deadline)
                continue
            ratio = diff_ratio(baseline, frame) if baseline is not None else 1.0
            if baseline is not None and ratio is not None and ratio < spec.diff_threshold:
                # 光标/时钟级噪声：不 OCR、不更新基线（防缓慢漂移被吞）。
                result.noise_frames += 1
                self._sleep(interval.on_unchanged(), deadline)
                continue
            result.frames_changed += 1
            baseline = frame
            interval.on_change()
            if mode == "change":
                if result.frames_changed > 1:
                    result.status = "changed"
                    break
                self._sleep(interval.current, deadline)
                continue
            text = frame.text
            if text is None:
                try:
                    text = self.source.read_text(frame)
                except Exception as exc:
                    result.errors += 1
                    result.last_error = _error_label(exc)
                    text = ""
                else:
                    result.ocr_reads += 1
            hit = self._match(text or "", disarmed, first_read=first_read)
            first_read = False
            if hit is not None:
                result.status = "hit"
                result.kind, result.term = hit
                break
            self._sleep(interval.current, deadline)
        result.finished_at = isoformat()
        payload = result.to_dict()
        self._audit(f"watch.{result.status}", payload)
        if result.status == "hit" and self.notify is not None:
            try:
                self.notify(payload)
            except Exception:
                pass  # 通知失败不重试、不升级为执行
        return result

    def _sleep(self, seconds: float, deadline: float) -> None:
        remaining = deadline - self.clock()
        if remaining <= 0:
            return
        wait = min(seconds, remaining)
        if self.stop_event.is_set():
            return
        # 分片等待以便停止信号（Ctrl+C/紧急停止/控制台停止）及时生效；
        # 注入的假 sleep 在测试中直接推进假时钟。
        self.sleep(wait)

    def _match(
        self, text: str, disarmed: set[str], *, first_read: bool
    ) -> tuple[str, str] | None:
        lowered = text.lower()
        for kind, terms in (
            ("failure", self.spec.failure_terms),
            ("success", self.spec.success_terms),
        ):
            for term in terms:
                present = term.lower() in lowered
                key = f"{kind}:{term.lower()}"
                if present and first_read and not self.spec.allow_initial:
                    disarmed.add(key)
                    continue
                if not present:
                    disarmed.discard(key)
                    continue
                if key in disarmed:
                    continue
                return kind, term
        return None


def wait_for_change(
    source: WatchSource,
    spec: WatchSpec,
    *,
    timeout_seconds: float | None = None,
    mask_config: MaskConfig | None = None,
    audit: AuditFn | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    stop_event: threading.Event | None = None,
) -> WatchResult:
    """Reserved pipeline primitive: block until the watched region changes.

    For future long-task waits (dialog/completion) instead of fixed sleeps.
    This version does not wire it into automatic execution; a change only
    tells the caller to re-observe/verify, approvals unchanged.
    """

    engine = WatchEngine(
        source, spec, mask_config=mask_config, audit=audit,
        clock=clock, sleep=sleep, stop_event=stop_event,
    )
    return engine.wait_for_change(timeout_seconds=timeout_seconds)


def _error_label(exc: Exception) -> str:
    code = getattr(exc, "code", None)
    return str(code) if code else type(exc).__name__


class VisionWatchSource:
    """Real frame source over the explicitly allowlisted capture helper.

    Foreground process is checked first: masked (deny/mask_all) apps are
    neither captured nor read. Capture itself re-verifies the foreground
    window and refuses password fields (existing helper contract). Frames
    stay in memory; only the digest/diff and, on change, OCR text are used.
    """

    def __init__(self, vision: Any, mask_config: MaskConfig | None = None) -> None:
        self.vision = vision
        self.mask_config = mask_config or MaskConfig()

    def _foreground_app(self) -> str:
        from .drivers.windows_uia import observe_foreground

        frame = observe_foreground(max_depth=1, max_elements=1, timeout=2.0)
        return str(frame.get("process") or "").lower()

    def next_frame(self) -> WatchFrame:
        app = self._foreground_app()
        if app and self.mask_config.decision_detail(app)["decision"] != "allow":
            return WatchFrame(app=app, masked=True)
        result = self.vision.capture(ocr=False, preview=True)
        app = str(result.get("app") or app)
        if self.mask_config.decision_detail(app)["decision"] != "allow":
            return WatchFrame(app=app, masked=True)
        jpeg = result.get("jpeg") or ""
        samples = base64.b64decode(jpeg) if isinstance(jpeg, str) and jpeg else None
        return WatchFrame(
            app=app,
            width=int(result.get("width") or 0),
            height=int(result.get("height") or 0),
            samples=samples,
        )

    def read_text(self, frame: WatchFrame) -> str:
        if self.mask_config.decision_detail(frame.app)["decision"] != "allow":
            return ""
        result = self.vision.capture(ocr=True, preview=False)
        app = str(result.get("app") or frame.app)
        if self.mask_config.decision_detail(app)["decision"] != "allow":
            return ""
        return str(result.get("text") or "")


class WatchService:
    """Single active watch for the control plane / console (thread-backed).

    Starting requires an explicit spec and a source factory supplied by the
    control plane (vision capture allowlist); without one, start fails
    closed with guidance instead of silently watching nothing.
    """

    def __init__(
        self,
        *,
        audit: AuditFn | None = None,
        mask_config_provider: Callable[[], MaskConfig] | None = None,
        source_factory: Callable[[MaskConfig], WatchSource] | None = None,
        source_available: Callable[[], bool] | None = None,
    ) -> None:
        self._audit = audit
        self._mask_config_provider = mask_config_provider or (lambda: MaskConfig())
        self._source_factory = source_factory
        self._source_available = source_available
        self._lock = threading.RLock()  # start() 内调用 status()，须可重入
        self._engine: WatchEngine | None = None
        self._thread: threading.Thread | None = None
        self._spec: WatchSpec | None = None
        self._result: WatchResult | None = None
        self._started_at: str | None = None

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
            return {
                "schema": WATCH_SCHEMA,
                "enabled": running,
                "state": "watching" if running else ("finished" if self._result else "idle"),
                "spec": self._spec.describe() if self._spec else None,
                "started_at": self._started_at,
                "last_result": self._result.to_dict() if self._result else None,
                "source_available": (
                    self._source_available()
                    if self._source_available is not None
                    else self._source_factory is not None
                ),
                "frames_persisted": False,
                "executes_on_hit": False,
                "note": (
                    "事件驱动感知 watch：默认关闭、显式启动；活动期 100ms 自适应截帧（空闲退避至 800ms）+哈希去重+"
                    "差分阈值，变化后才 OCR；命中只通知不执行，遮罩全程生效、帧不落盘。"
                    "非实时视频监控。见 ADR 0016。"
                ),
            }

    def start(self, spec: WatchSpec) -> dict[str, Any]:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise AppError("WATCH_ALREADY_RUNNING", "已有 watch 在运行，请先停止。", status=409)
            if self._source_factory is None or (
                self._source_available is not None and not self._source_available()
            ):
                raise AppError(
                    "WATCH_UNAVAILABLE",
                    "watch 需要显式截图授权：以 handrail serve --capture-app NAME.EXE "
                    "启动后才能从控制台开启（默认关闭、不采集）。",
                    status=409,
                )
            mask_config = self._mask_config_provider()
            source = self._source_factory(mask_config)
            engine = WatchEngine(
                source, spec, mask_config=mask_config, audit=self._audit
            )
            self._engine = engine
            self._spec = spec
            self._result = None
            self._started_at = isoformat()

            def _run() -> None:
                result = engine.run()
                with self._lock:
                    self._result = result

            self._thread = threading.Thread(
                target=_run, name="handrail-watch", daemon=True
            )
            self._thread.start()
            return self.status()

    def stop(self, *, by: str = "user") -> dict[str, Any]:
        with self._lock:
            engine, thread = self._engine, self._thread
        if engine is not None:
            engine.stop()
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        if self._audit is not None and engine is not None:
            try:
                self._audit("watch.stop_requested", {"by": by})
            except Exception:
                pass
        return self.status()


def format_watch(result: WatchResult) -> str:
    payload = result.to_dict()
    if result.status == "hit":
        label = "成功" if result.kind == "success" else "失败"
        headline = f"watch 命中{label}标签「{result.term}」（应用 {result.app or '未知'}），仅通知、未执行任何动作。"
    elif result.status == "timeout":
        headline = "watch 超时，未命中声明标签，未执行任何动作。"
    elif result.status == "stopped":
        headline = "watch 已停止，未执行任何动作。"
    else:
        headline = f"watch 结束：{result.status}。"
    return (
        f"{headline}\n"
        f"采样 {payload['frames_sampled']} 帧，变化 {payload['frames_changed']} 帧，"
        f"OCR {payload['ocr_reads']} 次，遮罩跳过 {payload['masked_skips']} 帧，"
        f"噪声 {payload['noise_frames']} 帧，错误 {payload['errors']} 次。"
        "帧不落盘，仅保留哈希与命中元数据。"
    )

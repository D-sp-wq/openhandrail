"""Task orchestration: observe -> plan -> policy -> act -> verify.

Key invariants:
* Only one task executes against the shared driver at a time.
* Stop is recorded immediately and blocks every later action or approval.
* A waiting approval is bound to task_id + step_seq + canonical action hash.
* After approval the worker re-evaluates policy and the action hash.
* Unverified actions are never reported as verified completion.
"""

from __future__ import annotations

import hashlib
import logging
import platform
import threading
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any

from . import __version__
from . import checkpoints
from .vision_loop import effect_possible, verify_effect
from . import workflow_templates
from .workflows import parse_workflow, plan_windows
from .domain import (
    MAX_GOAL_LENGTH,
    MAX_PLAN_STEPS,
    MAX_RECOVERIES,
    MAX_TASK_STEPS,
    TERMINAL_STATUSES,
    Action,
    ActionType,
    ActionResult,
    AppError,
    ExecutionMode,
    Observation,
    Plan,
    PlanStep,
    PolicyAction,
    RiskLevel,
    StepState,
    TaskStatus,
    VerificationStatus,
    VisionFrame,
    action_hash,
    canonical_json,
    sha256_hex,
    isoformat,
    new_id,
    parse_iso,
    utc_now,
)
from .drivers.base import DesktopDriver
from .drivers.sandbox import SandboxDriver
from .drivers.windows_probe import probe_supported
from .drivers.windows_vision import (
    MAX_VISION_FRAME_BYTES,
    MAX_VISION_FRAMES_PER_TASK,
    VISION_FRAME_MAX_EDGE,
    build_vision_frame,
)
from .drivers.windows_input_driver import ACTION_RESULT_CONTRACT, LAUNCH_CODES, input_supported
from .drivers.windows_uia_driver import uia_supported
from .drivers.macos_ax_driver import macos_ax_status
from .drivers.linux_atspi_driver import linux_atspi_status
from .drivers.macos_input_driver import macos_input_status
from .drivers.linux_input_driver import linux_input_status
from .clipboard import ApprovalRef, ClipboardService
from .hotkey import DEFAULT_HOTKEY, DEFAULT_SUMMON_HOTKEY, hotkey_supported
from .providers import (
    CATALOG,
    MAX_REQUEST_BYTES,
    DemoProvider,
    ModelProvider,
    ProviderConfig,
    ProviderError,
    build_provider,
    make_config,
    normalize_base_url,
    validate_api_key,
    validate_model_id,
)
from .browser_dom import BrowserDomObserver
from .privacy_mask import (
    MaskConfig,
    apply_mask_to_capture,
    apply_mask_to_observation,
    parse_mask_rules,
    rules_to_json,
    with_suggestions,
)
from .safety import PolicyDecision, SafetyPolicy, scan_untrusted_text
from .overlay import (
    CROSSCHECK_DIVERGENCE,
    CrossCheckProvider,
    CrossCheckResult,
    OverlayAnnotationService,
    PointAndSpeakResolver,
)
from .voice import TtsService, VoiceInputService, VoiceSessionController
from .watch import VisionWatchSource, WatchService, WatchSpec
from .storage import Repository
from .vault import CredentialVault, CredentialVaultError, SessionVault

logger = logging.getLogger("handrail.runtime")

MAX_ACTIVE_TASKS = 16
APPROVAL_TTL_SECONDS = 120.0
MAX_VISION_RETRIES = 2
# Only errors known to occur before dispatch. Never retry a driver failure,
# approval rejection, authorization error, or an uncertain result.
RETRYABLE_VISION_PLANS = frozenset({
    "NO_VISUAL_TARGET", "ELEMENT_AMBIGUOUS", "ELEMENT_NOT_FOUND", "ELEMENT_OFFSCREEN",
    "VISION_EFFECT_REQUIRED", "VISION_EFFECT_INVALID", "PROVIDER_INVALID_PLAN",
    "PROVIDER_UNAVAILABLE", "PROVIDER_TIMEOUT", "PROVIDER_UNREACHABLE",
})


class _Stopped(Exception):
    pass


@dataclass
class _TaskSession:
    driver: DesktopDriver
    vision_window: dict | None = None
    cond: threading.Condition = field(default_factory=threading.Condition)
    stop_event: threading.Event = field(default_factory=threading.Event)
    pause_requested: bool = False

    def request_pause(self) -> None:
        with self.cond:
            self.pause_requested = True
            self.cond.notify_all()

    def clear_pause(self) -> None:
        with self.cond:
            self.pause_requested = False
            self.cond.notify_all()

    def stop(self) -> None:
        self.stop_event.set()
        with self.cond:
            self.pause_requested = False
            self.cond.notify_all()


_DRIVER_TARGET_PLATFORMS: dict[str, str] = {
    "sandbox": "all",
    "windows-probe": "windows",
    "windows-uia": "windows",
    "windows-input": "windows",
    "macos-ax": "darwin",
    "macos-input": "darwin",
    "linux-atspi": "linux",
    "linux-input": "linux",
}

_CROSS_DRIVER_CLASSES: dict[str, tuple[str, str]] = {
    "macos-ax": ("macos_ax_driver", "MacAccessibilityObserver"),
    "macos-input": ("macos_input_driver", "MacInputDriver"),
    "linux-atspi": ("linux_atspi_driver", "LinuxAtSpiObserver"),
    "linux-input": ("linux_input_driver", "LinuxInputDriver"),
}

_CROSS_DRIVER_PROBES: dict[str, str] = {
    "macos-ax": "macos_ax_supported",
    "macos-input": "macos_input_supported",
    "linux-atspi": "linux_atspi_supported",
    "linux-input": "linux_input_supported",
}


def _cross_driver_available(driver_id: str) -> bool:
    """True only if the platform implementation is present *and* its capability
    probe reports the current host can run it.

    The probe (``*_supported()``) never touches real OS capabilities; it only
    checks the host platform. When a module exposes no probe it is treated as
    available purely by import, so partially-landed drivers stay honest.
    """

    module_name, class_name = _CROSS_DRIVER_CLASSES[driver_id]
    try:
        module = __import__(f"handrail.drivers.{module_name}", fromlist=[class_name])
        if getattr(module, class_name, None) is None:
            return False
        probe = getattr(module, _CROSS_DRIVER_PROBES.get(driver_id, ""), None)
        if callable(probe):
            return bool(probe())
        return True
    except Exception:
        return False


def platform_driver_matrix(current_platform: str | None = None) -> dict[str, dict[str, object]]:
    """Honest per-driver platform support matrix for doctor/system_info (ADR 0026).

    Reports ``supported`` (target platform matches) and ``available`` (capability
    probe/import succeeds) plus a downgrade ``reason`` for each driver id. Never
    instantiates an unavailable cross-platform driver.
    """

    if current_platform is None:
        current_platform = platform.system().lower()

    matrix: dict[str, dict[str, object]] = {}

    def add(driver_id: str, target: str, supported: bool, available: bool, reason: str) -> None:
        matrix[driver_id] = {
            "platform": target,
            "supported": supported,
            "available": available,
            "reason": reason,
        }

    add("sandbox", "all", True, True, "")
    on_windows = current_platform == "windows"
    add("windows-probe", "windows", on_windows and probe_supported(),
        on_windows and probe_supported(), "" if on_windows else "仅在 Windows 上可用")
    add("windows-uia", "windows", on_windows and uia_supported(),
        on_windows and uia_supported(), "" if on_windows else "仅在 Windows 上可用")
    add("windows-input", "windows", on_windows and input_supported(),
        on_windows and input_supported(), "" if on_windows else "仅在 Windows 上可用")

    for driver_id in ("macos-ax", "macos-input", "linux-atspi", "linux-input"):
        target = _DRIVER_TARGET_PLATFORMS[driver_id]
        if current_platform != target:
            add(driver_id, target, False, False,
                "仅在 macOS 上可用" if target == "darwin" else "仅在 Linux 上可用")
            continue
        available = _cross_driver_available(driver_id)
        add(driver_id, target, True, available, "" if available else "驱动实现尚未提供（预览）")
    return matrix


class ControlPlane:
    def __init__(
        self,
        repository: Repository,
        driver: DesktopDriver | None = None,
        vault: CredentialVault | None = None,
        *,
        approval_ttl_seconds: float = APPROVAL_TTL_SECONDS,
        crosscheck: CrossCheckProvider | None = None,
    ) -> None:
        self.repo = repository
        self.driver: DesktopDriver = driver or SandboxDriver()
        self.vision = None
        # 等待审批的坐标点击所绑定的内存截图帧（ADR 0018）；仅用于点击前预览，
        # 不落盘、不进任务 JSON，审批解决/任务停止或结束时清除。
        self._approval_frames: dict[str, VisionFrame] = {}
        self.stream = None
        self.policy = SafetyPolicy()
        self.vault = vault or SessionVault()
        self.approval_ttl_seconds = float(approval_ttl_seconds)
        self._lock = threading.RLock()
        self._exec_lock = threading.Lock()
        self._sessions: dict[str, _TaskSession] = {}
        self._private_sandboxes: dict[str, SandboxDriver] = {}
        self._last_shared_task: str | None = None
        self._revision_source: str | None = None
        self._recovery_id: str | None = None
        self._provider_revision = {provider_id: 0 for provider_id in CATALOG}
        self._threads: set[threading.Thread] = set()
        self._emergency_hotkey: Any | None = None
        self._summon_hotkey: Any | None = None
        self._last_emergency_stop_at: str | None = None
        self._emergency_stop_count = 0
        self._provider_state: dict[str, dict[str, Any]] = {}
        for provider_id, caps in CATALOG.items():
            self._provider_state[provider_id] = {
                "model": caps.default_model if provider_id == "demo" else "",
                "base_url": caps.default_base_url,
                "api_key": None,
                "key_source": "none",
                "configured": provider_id == "demo",
            }
        self.mask_config = MaskConfig()
        self.voice = VoiceInputService(enabled=False)
        self.tts = TtsService(enabled=False)
        self.voice_session = VoiceSessionController(pause_active=self._interrupt_active_task)
        self.browser_dom = BrowserDomObserver(enabled=False)
        # 剪贴板受控读写（ADR 0027）：默认关闭；写入为外部副作用，须逐次审批；
        # 审计仅记录长度与类别，内容仅内存流转、不落盘。
        self.clipboard = ClipboardService(enabled=False, audit=self.repo.append_audit)
        # 屏幕引导增强（ADR 0032）：只读标注/指向并口述与可选第二模型核验。
        # 第二模型核验默认关闭（crosscheck=None）：未接入时规划/审批行为完全不变。
        self.crosscheck: CrossCheckProvider | None = crosscheck
        self.overlay = OverlayAnnotationService()
        self.point_and_speak_resolver = PointAndSpeakResolver()
        # 事件驱动低频感知 watch（ADR 0016）：默认关闭、无活跃 watch；
        # 帧源仅在显式截图授权（vision）存在时可用，命中只通知不执行。
        self.watch = WatchService(
            audit=self.repo.append_audit,
            mask_config_provider=lambda: self.mask_config,
            source_factory=lambda mask: VisionWatchSource(self.vision, mask),
            source_available=lambda: self.vision is not None and not getattr(self.driver, "capsule_input", False),
        )
        self._load_persisted_mask()
        if getattr(self.driver, "capsule_input", False):
            self.driver.masked = lambda app: self.mask_config.decision_detail(app)["decision"] != "allow"
        self._load_persisted_providers()
        self._recover_interrupted_tasks()

    # ---------------------------------------------------------- privacy mask
    def _load_persisted_mask(self) -> None:
        raw = self.repo.load_privacy_mask()
        try:
            rules = parse_mask_rules(raw.get("rules"))
        except AppError:
            rules = ()
        if rules:
            self.mask_config = MaskConfig(rules=rules, source="console")

    def get_privacy_mask(self) -> dict[str, Any]:
        with self._lock:
            return self.mask_config.describe()

    def update_privacy_mask(
        self, rules: Any = None, *, apply_suggestions: bool = False,
        source: str = "console", persist: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            config = MaskConfig(
                rules=parse_mask_rules(rules) if rules is not None else self.mask_config.rules,
                source=source,
            )
            if apply_suggestions:
                config = with_suggestions(config)
            self.mask_config = config
            if persist:
                self.repo.save_privacy_mask({"rules": rules_to_json(config.rules)})
            self.repo.append_audit(
                "privacy_mask.configured",
                {"source": source, "rules": rules_to_json(config.rules),
                 "apply_suggestions": bool(apply_suggestions)},
            )
            return config.describe()

    def set_mask_config(self, config: MaskConfig, *, persist: bool = False) -> None:
        """Install a startup (CLI/config-file) mask config; audited."""
        with self._lock:
            self.mask_config = config
            if persist:
                self.repo.save_privacy_mask({"rules": rules_to_json(config.rules)})
            self.repo.append_audit(
                "privacy_mask.configured",
                {"source": config.source, "rules": rules_to_json(config.rules),
                 "apply_suggestions": False},
            )

    def audit_mask_decision(self, detail: dict[str, Any], *, surface: str,
                            task_id: str | None = None) -> None:
        if not self.mask_config.rules:
            return
        payload = {**detail, "surface": surface}
        self.repo.append_audit("privacy_mask.decision", payload)
        if task_id:
            try:
                self.repo.append_event(task_id, "privacy_mask.decision", payload)
            except AppError:
                pass

    def mask_capture_result(self, result: dict[str, Any], *, surface: str) -> dict[str, Any]:
        masked, detail = apply_mask_to_capture(result, self.mask_config)
        self.audit_mask_decision(detail, surface=surface)
        return masked

    # ------------------------------------------------- watch (ADR 0016)
    def watch_status(self) -> dict[str, Any]:
        return self.watch.status()

    def start_watch(self, spec: WatchSpec) -> dict[str, Any]:
        if getattr(self.driver, "capsule_input", False):
            raise AppError("CAPSULE_CAPTURE_DENIED", "桌面视觉授权不包含持续监看。", status=403)
        return self.watch.start(spec)

    def stop_watch(self, *, by: str = "user") -> dict[str, Any]:
        return self.watch.stop(by=by)

    # ------------------------------------------------------------- lifecycle
    def _load_persisted_providers(self) -> None:
        """Restore non-secret settings and opt-in credentials for a persistent vault."""

        if not self.vault.persistent:
            return
        settings = self.repo.load_provider_settings()
        with self._lock:
            for provider_id, entry in settings.items():
                caps = CATALOG.get(provider_id)
                if caps is None or provider_id == "demo":
                    continue
                try:
                    model = validate_model_id(entry["model"]) if entry.get("model") else ""
                    base_url = (
                        normalize_base_url(entry.get("base_url"), caps.default_base_url)
                        if entry.get("base_url")
                        else caps.default_base_url
                    )
                except AppError as exc:
                    logger.warning(
                        "Ignoring invalid persisted provider config for %s: %s",
                        provider_id,
                        exc.code,
                    )
                    continue
                state = self._provider_state[provider_id]
                state["model"] = model
                state["base_url"] = base_url
                if not caps.requires_api_key and model:
                    state["configured"] = True
            for provider_id, caps in CATALOG.items():
                if provider_id == "demo":
                    continue
                try:
                    secret = self.vault.get(provider_id)
                except AppError as exc:
                    logger.warning(
                        "Could not read persisted credential for %s: %s",
                        provider_id,
                        exc.code,
                    )
                    continue
                except Exception:
                    logger.warning("Could not read persisted credential for %s", provider_id)
                    continue
                if not secret:
                    continue
                try:
                    validated = validate_api_key(secret)
                except AppError as exc:
                    logger.warning(
                        "Ignoring invalid persisted credential for %s: %s",
                        provider_id,
                        exc.code,
                    )
                    continue
                if not validated:
                    continue
                state = self._provider_state[provider_id]
                state["api_key"] = validated
                state["key_source"] = "keyring"
                if state["model"] and state["base_url"] and (validated or not caps.requires_api_key):
                    state["configured"] = True

    def _persist_provider_settings_locked(self) -> None:
        if not self.vault.persistent:
            return
        settings: dict[str, dict[str, str]] = {}
        for provider_id, state in self._provider_state.items():
            if provider_id == "demo":
                continue
            if not (state["model"] or state["api_key"] or state["configured"]):
                continue
            entry: dict[str, str] = {}
            if state["model"]:
                entry["model"] = state["model"]
            if state["base_url"]:
                entry["base_url"] = state["base_url"]
            if entry:
                settings[provider_id] = entry
        self.repo.save_provider_settings(settings)

    def _apply_vault_action_locked(self, provider_id: str, action: tuple[str, str] | None) -> None:
        if action is None:
            return
        kind, value = action
        try:
            if kind == "set":
                self.vault.set(provider_id, value)
            elif kind == "delete":
                self.vault.delete(provider_id)
            else:  # pragma: no cover - internal programming error
                raise RuntimeError(f"unknown vault action: {kind}")
        except AppError:
            raise
        except Exception as exc:
            raise CredentialVaultError("系统凭据库操作失败；Provider 配置未修改。") from exc

    def _recover_interrupted_tasks(self) -> None:
        """Restart: fail interrupted tasks; offer checkpoint recovery once.

        Only the most recent task whose checkpoint prefix is fully verified
        (shared driver, act mode, no consumed approval, recoveries left)
        keeps a recovery offer. Any pending approval is discarded, never
        revived; recovery re-observes and fails closed on frame drift.
        """
        now = isoformat()
        with self._lock:
            tasks = self.repo.unfinished_tasks(include_recovery=True)
            candidate = None
            for task in sorted(tasks, key=lambda t: t.get("updated_at", ""), reverse=True):
                cp = task.get("checkpoint") or {}
                if (
                    task.get("mode") == ExecutionMode.ACT.value
                    and not task.get("remote_desktop")
                    and not task.get("capsule_vision")
                    and task.get("driver_id") == self.driver.capabilities().id
                    and cp.get("verified")
                    and cp.get("next_step") == task.get("current_step", 0) > 0
                    and int(task.get("recovery_count", 0)) < MAX_RECOVERIES
                    and not any(step.get("approval") for step in task.get("plan", []))
                ):
                    candidate = task["id"]
                    break
            for task in tasks:
                if task["id"] == candidate:
                    task["status"] = TaskStatus.FAILED.value
                    task["verification"] = VerificationStatus.UNVERIFIED.value
                    task["pending_approval"] = None
                    task["can_recover"] = True
                    task["error_code"] = "INTERRUPTED_BY_RESTART"
                    task["error_message"] = "服务重启导致任务中断；可从已验证检查点手动恢复，未执行动作不会自动重放，待审批已作废。"
                    task["result_summary"] = "任务因服务重启中断，可从检查点恢复。"
                    task["version"] = int(task.get("version", 0)) + 1
                    task["updated_at"] = now
                    self.repo.save_task(task)
                    self.repo.append_event(task["id"], "checkpoint.recovery_offered",
                                           {"reason": "restart", "next_step": task["current_step"]})
                    self._recovery_id = task["id"]
                    self._last_shared_task = task["id"]
                    continue
                if task.get("can_recover"):
                    task["can_recover"] = False
                    self._persist_locked(task)
                    self.repo.append_event(task["id"], "checkpoint.invalidated", {"reason": "restart"})
                    continue
                if task["status"] in {s.value for s in TERMINAL_STATUSES}:
                    continue
                task["status"] = TaskStatus.FAILED.value
                task["verification"] = VerificationStatus.UNVERIFIED.value
                task["pending_approval"] = None
                task["error_code"] = "INTERRUPTED_BY_RESTART"
                task["error_message"] = "服务重启导致任务中断；未执行的动作不会自动重放。"
                task["result_summary"] = "任务因服务重启而安全终止，请重新发起。"
                task["version"] = int(task.get("version", 0)) + 1
                task["updated_at"] = now
                self.repo.save_task(task)
                self.repo.append_event(
                    task["id"],
                    "task.failed",
                    {"error_code": "INTERRUPTED_BY_RESTART", "error_message": task["error_message"]},
                )

    def shutdown(self, timeout: float = 3.0) -> None:
        if getattr(self.driver, "capsule_input", False):
            self.driver.clear_highlight()
        self.watch.stop(by="shutdown")
        if self._summon_hotkey is not None:
            try:
                self._summon_hotkey.stop()
            except Exception:  # pragma: no cover - defensive containment
                logger.warning("Could not stop the summon hotkey listener during shutdown")
        if self._emergency_hotkey is not None:
            try:
                self._emergency_hotkey.stop()
            except Exception:  # pragma: no cover - defensive containment
                logger.warning("Could not stop the emergency hotkey listener during shutdown")
        active = [task["id"] for task in self.repo.unfinished_tasks()]
        for task_id in active:
            try:
                self.stop_task(task_id)
            except AppError:
                pass
        with self._lock:
            threads = list(self._threads)
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(timeout=timeout)

    # -------------------------------------------------------------- providers
    def _public_provider(self, provider_id: str) -> dict[str, Any]:
        caps = CATALOG[provider_id]
        state = self._provider_state[provider_id]
        return {
            **caps.to_dict(),
            "config": {
                "revision": self._provider_revision[provider_id],
                "endpoint_id": hashlib.sha256((state["base_url"] or "").encode()).hexdigest(),
                "model": state["model"],
                "base_url": state["base_url"],
                "has_api_key": bool(state["api_key"]),
                "key_source": state["key_source"],
                "configured": bool(state["configured"]),
            },
        }

    def list_providers(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._public_provider(provider_id) for provider_id in CATALOG]

    def configure_provider(
        self,
        provider_id: str,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        remember_key: bool = False,
        clear_api_key: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if provider_id not in CATALOG:
                raise ProviderError("INVALID_PROVIDER", f"未知的 Provider：{provider_id}", status=400)
            caps = CATALOG[provider_id]
            if provider_id == "demo":
                return self._public_provider("demo")
            if remember_key and clear_api_key:
                raise AppError(
                    "INVALID_REQUEST",
                    "remember_key 与 clear_api_key 不能同时为 true。",
                    status=422,
                )
            if remember_key and not self.vault.persistent:
                raise AppError(
                    "CREDENTIAL_VAULT_UNAVAILABLE",
                    "当前凭据后端仅支持进程内存（未检测到可用的系统凭据库适配器）；API Key 不会被持久化。",
                    status=503,
                )

            state = self._provider_state[provider_id]
            existing_key = state["api_key"]
            existing_source = state["key_source"] if existing_key else "none"
            vault_action: tuple[str, str] | None = None
            if clear_api_key:
                new_key: str | None = None
                key_source = "none"
                if self.vault.persistent:
                    vault_action = ("delete", "")
            elif api_key:
                new_key = api_key
                key_source = "keyring" if remember_key else "session"
                if remember_key:
                    vault_action = ("set", api_key)
                elif existing_source == "keyring":
                    vault_action = ("delete", "")
            else:
                new_key = existing_key
                key_source = existing_source
                if remember_key:
                    if not existing_key:
                        raise AppError(
                            "NO_API_KEY_TO_REMEMBER",
                            "没有可保存的 API Key；请先输入密钥，或取消“记住密钥”。",
                            status=422,
                        )
                    if existing_source != "keyring":
                        key_source = "keyring"
                        vault_action = ("set", existing_key)

            resolved_model = (model if model is not None and model.strip() else state["model"] or caps.default_model).strip()
            resolved_base = (base_url or state["base_url"] or caps.default_base_url).strip()
            if clear_api_key and caps.requires_api_key:
                normalized_model = validate_model_id(resolved_model) if resolved_model else ""
                normalized_base = normalize_base_url(resolved_base, caps.default_base_url)
                if vault_action is not None and not self.vault.persistent:
                    vault_action = None
                self._apply_vault_action_locked(provider_id, vault_action)
                state.update(
                    {
                        "model": normalized_model,
                        "base_url": normalized_base,
                        "api_key": None,
                        "key_source": "none",
                        "configured": False,
                    }
                )
                self._provider_revision[provider_id] += 1
                self._persist_provider_settings_locked()
                return self._public_provider(provider_id)
            config = make_config(
                provider_id,
                model=resolved_model,
                base_url=resolved_base,
                api_key=new_key,
            )
            if vault_action is not None and vault_action[0] == "set":
                if not config.api_key:  # defensive: set is only requested with a validated key
                    raise AppError("INVALID_API_KEY", "API Key 格式无效。", status=400)
                vault_action = ("set", config.api_key)
            if vault_action is not None and vault_action[0] == "delete" and not self.vault.persistent:
                vault_action = None
            self._apply_vault_action_locked(provider_id, vault_action)

            state.update(
                {
                    "model": config.model,
                    "base_url": config.base_url,
                    "api_key": config.api_key,
                    "key_source": key_source if config.api_key else "none",
                    "configured": True,
                }
            )
            self._provider_revision[provider_id] += 1
            self._persist_provider_settings_locked()
            return self._public_provider(provider_id)

    def test_provider(
        self,
        provider_id: str,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if provider_id not in CATALOG:
                raise ProviderError("INVALID_PROVIDER", f"未知的 Provider：{provider_id}", status=400)
            if provider_id == "demo":
                provider = DemoProvider()
            else:
                state = self._provider_state[provider_id]
                key = api_key or state["api_key"]
                config = make_config(
                    provider_id,
                    model=model or state["model"] or CATALOG[provider_id].default_model,
                    base_url=base_url or state["base_url"],
                    api_key=key,
                )
                provider = build_provider(config)
        message = provider.test_connection()
        return {"ok": True, "provider_id": provider_id, "message": message}

    def _provider_locked(self, provider_id: str) -> ModelProvider:
        if provider_id not in CATALOG:
            raise ProviderError("INVALID_PROVIDER", f"未知的 Provider：{provider_id}", status=400)
        if provider_id == "demo":
            return DemoProvider()
        state = self._provider_state[provider_id]
        if not state["configured"]:
            raise ProviderError(
                "PROVIDER_NOT_CONFIGURED",
                "该 Provider 尚未配置；请先在模型设置中填写模型与凭据并保存。",
                status=400,
            )
        key = state["api_key"]
        config = make_config(
            provider_id,
            model=state["model"],
            base_url=state["base_url"],
            api_key=key,
        )
        return build_provider(config)

    def text_request(self, provider_id: str, revision: int, system: str, user: str, max_tokens: int) -> str:
        """Bind one text request to the destination the user reviewed. Never persist source data."""
        with self._lock:
            if not isinstance(provider_id, str) or provider_id == "demo" or provider_id not in CATALOG:
                raise AppError("INVALID_PROVIDER", "请选择已配置的真实模型。", status=422)
            if type(revision) is not int or revision != self._provider_revision[provider_id]:
                raise AppError("PROVIDER_CHANGED", "模型配置已更改，请刷新并重新确认。", status=409)
            provider = self._provider_locked(provider_id)
        reply = provider.generate(system, user, max_tokens)
        with self._lock:
            if revision != self._provider_revision[provider_id]:
                raise AppError("PROVIDER_CHANGED", "模型配置已更改，已丢弃原回答。", status=409)
        return reply

    # ---------------------------------------------------------------- system
    def system_info(self) -> dict[str, Any]:
        capsule = getattr(self.driver, "capsule_input", False)
        return {
            "capsule_vision": bool(capsule and getattr(self.vision, "vision", False)),
            "capsule_windows": sorted(self.driver.registered) if capsule else [],
            "name": "OpenHandrail",
            "version": __version__,
            "runtime": "python",
            "python": platform.python_version(),
            "platform": platform.system().lower(),
            "platform_detail": platform.platform(),
            "driver": self.driver.capabilities().to_dict(),
            "platform_drivers": platform_driver_matrix(),
            "macos_ax": macos_ax_status(),
            "linux_atspi": linux_atspi_status(),
            "macos_input": macos_input_status(),
            "linux_input": linux_input_status(),
            "native_probe": {
                "windows_supported": probe_supported(),
                "real_desktop_input": False,
                "status": "preview" if probe_supported() else "unavailable",
            },
            "uia_observer": {
                "supported": uia_supported(),
                "enabled": self.driver.capabilities().id in {"windows-uia", "windows-input"},
                "real_desktop_input": False,
                "status": "preview" if uia_supported() else "unavailable",
            },
            "input_control": {
                "supported": input_supported(),
                "allowed_apps": list(getattr(self.driver, "allowed_apps", ())),
                "enabled": self.driver.capabilities().id == "windows-input",
                "real_desktop_input": bool(self.driver.capabilities().real_input),
                "status": "preview" if input_supported() else "unavailable",
                "actions": list(self.driver.capabilities().actions)
                if self.driver.capabilities().id == "windows-input"
                else [],
                "result_contract": {
                    action: sorted(codes)
                    for action, codes in {**ACTION_RESULT_CONTRACT, "open_app": LAUNCH_CODES}.items()
                    if action in self.driver.capabilities().actions
                }
                if self.driver.capabilities().id == "windows-input"
                else {},
            },
            "privacy_mask": self.mask_config.describe(),
            "vision_input": self.vision_input_info(),
            "voice": self.voice.status(),
            "clipboard": self.clipboard.describe(),
            "browser_dom": self.browser_dom.describe(),
            "watch": self.watch.status(),
            "overlay": self.overlay.describe(),
            "crosscheck": self.crosscheck_info(),
            "emergency_stop": self.emergency_stop_info(),
            "summon_hotkey": self.summon_hotkey_info(),
            "safety": self.policy.describe(),
            "storage": {"backend": "sqlite", "screenshots_persisted": False, "keys_persisted_in_db": False},
            "credential_vault": self._credential_vault_info(),
            "limits": {
                "max_goal_length": MAX_GOAL_LENGTH,
                "max_plan_steps": MAX_PLAN_STEPS,
                "max_task_steps": MAX_TASK_STEPS,
                "max_recoveries": MAX_RECOVERIES,
                "max_active_tasks": MAX_ACTIVE_TASKS,
                "approval_ttl_seconds": int(self.approval_ttl_seconds),
            },
            "boundary": "local-loopback-only",
            "remote_pairing": "disabled",
        }

    def crosscheck_info(self) -> dict[str, Any]:
        """Read-only status of the optional second-model verification (ADR 0032)."""

        enabled = self.crosscheck is not None
        return {
            "enabled": enabled,
            "default": "off",
            "stops_at_divergence": True,
            "replaces_server_policy": False,
            "note": (
                "第二模型核验已启用：仅在执行模式下对非硬性禁止动作核验，分歧降级为逐次审批，"
                "硬性禁止不可绕过、不替代服务端策略。见 ADR 0032。"
                if enabled
                else "第二模型核验默认关闭；未接入 provider 时规划、审批与执行行为完全不变。"
            ),
        }

    def overlay_annotations(
        self,
        *,
        app: str | None = None,
        mode: str = "numbered",
        elements: Any = None,
    ) -> dict[str, Any]:
        """Read-only numbered/grid annotations; never injects input (ADR 0032)."""

        if elements is not None:
            return self.overlay.annotate(elements, mode=mode, app=app or "")
        observation = self.driver.observe(None)
        return self.overlay.annotate_observation(observation, mode=mode, app=app or observation.app)

    def overlay_point_and_speak(self, *, region: Any, utterance: str) -> dict[str, Any]:
        """Rank candidate targets for a pointer region + utterance; confirm before approval."""

        observation = self.driver.observe(None)
        return self.point_and_speak_resolver.resolve(
            observation.elements, region=region, utterance=utterance, app=observation.app
        )

    def vision_input_info(self) -> dict[str, Any]:
        """Read-only status of the opt-in vision observation input (ADR 0017)."""

        vision = self.vision
        enabled = bool(vision is not None and getattr(vision, "vision", False) is True)
        apps = list(getattr(vision, "apps", ()) or ()) if vision is not None else []
        return {
            "supported": bool(uia_supported()),
            "enabled": enabled,
            "capture_apps": apps if enabled else [],
            "providers_with_image_input": sorted(
                provider_id for provider_id, caps in CATALOG.items() if caps.supports_image_input
            ),
            "frames_persisted": False,
            "limits": {
                "max_frame_edge": VISION_FRAME_MAX_EDGE,
                "max_frame_bytes": MAX_VISION_FRAME_BYTES,
                "max_frames_per_task": MAX_VISION_FRAMES_PER_TASK,
                "max_request_bytes": MAX_REQUEST_BYTES,
            },
            "note": (
                "胶囊视觉规划 Preview（ADR 0022、0024），默认关闭。单步按次确认，连续模式按任务确认，"
                "最多发送 8 轮所选窗口的画面与控件信息。截图只在内存中，采集失败则停止。"
            ) if getattr(self.driver, "capsule_input", False) else (
                "视觉输入 Preview（ADR 0017），默认关闭：仅在 windows-uia / windows-input 驱动下，"
                "同时显式指定 --vision 与 --capture-app 才采集；截图只在内存，不落盘、不进 SQLite/事件/导出；"
                "隐私遮罩先于采集；只对声明 supports_image_input 的 Provider 附带图像；"
                "失败/超时降级为无图规划；真实视觉模型尚未实测。"
            ),
        }

    def approval_preview(self, task_id: str) -> dict[str, Any]:
        """Ephemeral preview of a coordinate click or a visual capsule action."""

        with self._lock:
            self._sweep_expired_locked()
            task = self.repo.get_task(task_id)
            if task is None:
                raise AppError("TASK_NOT_FOUND", "任务不存在。", status=404)
            pending = task.get("pending_approval") or {}
            action = pending.get("action") if isinstance(pending.get("action"), dict) else {}
            step_seq = pending.get("step_seq")
            plan = task.get("plan") or []
            step = plan[step_seq] if isinstance(step_seq, int) and 0 <= step_seq < len(plan) else {}
            binding = step.get("target_frame") if isinstance(step, dict) else None
            frame = self._approval_frames.get(task_id)
            visual = task.get("capsule_vision")
            if (task["status"] != TaskStatus.WAITING_APPROVAL.value
                    or (not visual and action.get("type") != ActionType.CLICK_AT)
                    or (visual and frame and self.driver.masked(frame.app))):
                self._approval_frames.pop(task_id, None)
                raise AppError("APPROVAL_PREVIEW_UNAVAILABLE", "当前没有可用的审批预览画面。", status=409)
            if (
                not isinstance(binding, dict)
                or frame is None
                or frame.sha256 != binding.get("sha256")
            ):
                raise AppError("APPROVAL_PREVIEW_UNAVAILABLE", "当前没有可用的审批预览画面。", status=409)
            return {
                "task_id": task_id,
                "step_seq": step_seq,
                "action_hash": pending.get("action_hash"),
                "x": action.get("x"),
                "y": action.get("y"),
                "target_rect": binding.get("target_rect"),
                "label": action.get("label"),
                "mime": frame.mime,
                "width": frame.width,
                "height": frame.height,
                "jpeg": frame.data_b64,
                "frames_persisted": False,
                "note": "仅展示本次规划的内存截图，批准仅对当前画面生效。",
            }

    @staticmethod
    def _frame_window_binding(observation: Observation) -> dict[str, Any] | None:
        state = observation.state if isinstance(observation.state, dict) else {}
        window = state.get("window")
        if not isinstance(window, dict):
            return None
        try:
            hwnd = int(window.get("hwnd") or 0)
            pid = int(window.get("pid") or 0)
        except (TypeError, ValueError):
            return None
        if hwnd <= 0 or pid <= 0:
            return None
        binding: dict[str, Any] = {
            "hwnd": hwnd,
            "pid": pid,
            "process": str(window.get("process") or ""),
            "title": str(window.get("title") or ""),
        }
        if window.get("runtime_id"):
            binding["runtime_id"] = str(window["runtime_id"])
        return binding

    def _vision_frames_used(self, task_id: str) -> int:
        """Count frames already attached across this task's planning segments."""

        return sum(
            1
            for event in self.repo.list_events(task_id)
            if event["type"] == "observation.captured"
            and isinstance((event.get("payload") or {}).get("vision_frame"), dict)
            and event["payload"]["vision_frame"].get("attached") is True
        )

    def _credential_vault_info(self) -> dict[str, Any]:
        persistent = bool(self.vault.persistent)
        if persistent:
            note = (
                f"已检测到 {self.vault.label}：保存时显式启用“记住密钥”才会把 API Key 交给系统凭据库；"
                "不启用时仅保留在服务进程内存。清除密钥会同时删除系统凭据库中的条目。"
            )
            degraded_reason = None
        else:
            note = (
                "当前凭据后端仅支持服务进程内存，重启后需重新输入密钥；"
                "未检测到可用的系统凭据库后端（Windows 凭据管理器 / macOS 钥匙串 / Linux Secret Service），"
                "API Key 仅保存在本次会话内存。"
            )
            degraded_reason = "未检测到可用的系统凭据库后端，API Key 仅保存在本次会话内存。"
        return {
            "backend": self.vault.backend_name(),
            "label": self.vault.label,
            "default": "session-memory",
            "persistent_keyring_enabled": persistent,
            "remember_key_supported": persistent,
            "degraded": not persistent,
            "degraded_reason": degraded_reason,
            "note": note,
        }

    # ------------------------------------------------------------------ tasks
    def list_tasks(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            self._sweep_expired_locked()
            tasks = self.repo.list_tasks(limit=limit)
        return [self._task_summary(task) for task in tasks]

    def get_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            self._sweep_expired_locked()
            task = self.repo.get_task(task_id)
            if task is None:
                raise AppError("TASK_NOT_FOUND", "任务不存在。", status=404)
            if task.get("can_revise") and self._revision_source != task_id:
                task["can_revise"] = False
            if task.get("input_stopping") and task_id not in self._sessions:
                task.pop("input_stopping")
            return task

    def get_events(self, task_id: str, after_seq: int = 0) -> dict[str, Any]:
        self.get_task(task_id)
        events = self.repo.list_events(task_id, after_seq=after_seq)
        return {"events": events, "next_cursor": events[-1]["seq"] if events else after_seq}

    def export_task(self, task_id: str) -> dict[str, Any]:
        self.get_task(task_id)
        return self.repo.export_task(task_id)

    def clear_history(self) -> dict[str, Any]:
        with self._lock:
            if self.repo.unfinished_tasks():
                raise AppError(
                    "ACTIVE_TASKS_EXIST",
                    "请先停止正在运行或等待审批的任务，再清空历史。",
                    status=409,
                )
            count = self.repo.clear_all()
            self._recovery_id = None
            return {"cleared": count}

    def create_task(self, *, goal: str, mode: str = "act", provider_id: str = "demo",
                    private_sandbox: bool = False, remote_desktop: bool = False,
                    vision_revision: int | None = None, vision_apps: list[str] | None = None,
                    _workflow: dict[str, Any] | None = None, _revision: dict | None = None) -> dict[str, Any]:
        if private_sandbox and provider_id != "demo":
            raise AppError("INVALID_DRIVER", "独立沙盒仅供演示任务使用。", status=422)
        if not isinstance(goal, str):
            raise AppError("INVALID_GOAL", "任务目标必须是文本。", status=422)
        cleaned_goal = goal.strip()
        if remote_desktop:
            if private_sandbox or provider_id != "demo" or self.driver.capabilities().id != "windows-input":
                raise AppError("INVALID_DRIVER", "手机真实操作仅支持 Windows 本地受控流程。", status=403)
            parse_workflow(cleaned_goal, self.driver.allowed_apps)
        if not 1 <= len(cleaned_goal) <= MAX_GOAL_LENGTH:
            raise AppError("INVALID_GOAL", f"任务目标长度必须在 1–{MAX_GOAL_LENGTH} 字符之间。", status=422)
        if any(ord(ch) < 32 and ch not in "\n\t" for ch in cleaned_goal):
            raise AppError("INVALID_GOAL", "任务目标不能包含控制字符。", status=422)
        try:
            execution_mode = ExecutionMode(mode)
        except ValueError as exc:
            raise AppError("INVALID_MODE", "mode 必须是 act、dry_run 或 guide。", status=422) from exc
        if not isinstance(provider_id, str) or provider_id not in CATALOG:
            raise AppError("INVALID_PROVIDER", "未知的模型 Provider。", status=422)
        capsule = getattr(self.driver, "capsule_input", False)
        visual = capsule and provider_id != "demo"
        if vision_apps is not None:
            if (not visual or execution_mode != ExecutionMode.ACT or not isinstance(vision_apps, list)
                    or not vision_apps or len(vision_apps) > len(self.driver.allowed_apps)
                    or not all(isinstance(a, str) and a in self.driver.allowed_apps for a in vision_apps)
                    or len(set(vision_apps)) != len(vision_apps)
                    or any(self.driver.masked(self.driver.app_names[a]) for a in vision_apps)):
                raise AppError("INVALID_VISION_SCOPE", "连续规划只允许选择本次已授权、未遮罩的应用。", status=403)
            vision_apps = list(vision_apps)
        if capsule:
            if remote_desktop or private_sandbox or _workflow:
                raise AppError("CAPSULE_LOCAL_ONLY", "真实胶囊不接受远程任务或工作流回放。", status=403)
            if not visual:
                self.driver.validate_goal(cleaned_goal, execution_mode)

        with self._lock:
            if visual:
                if (not getattr(self.vision, "vision", False) or not CATALOG[provider_id].supports_image_input
                        or type(vision_revision) is not int):
                    raise AppError("VISION_CONSENT_REQUIRED", "请先授权视觉并确认本次模型和截图传输。", status=403)
                if vision_revision != self._provider_revision[provider_id]:
                    raise AppError("PROVIDER_CHANGED", "视觉模型配置已改变，请重新核对发送目标。", status=409)
                if self._sessions or self.repo.unfinished_tasks():
                    raise AppError("VISION_BUSY", "当前还有任务，不能排队延迟截取前台窗口。", status=409)
            self._provider_locked(provider_id)  # validates config before creating any task
            if len(self.repo.unfinished_tasks()) >= MAX_ACTIVE_TASKS:
                raise AppError(
                    "RATE_LIMITED",
                    "活跃任务已达上限，请等待、停止或清除已有任务。",
                    status=429,
                )
            now = isoformat()
            caps = CATALOG[provider_id]
            state = self._provider_state[provider_id]
            task: dict[str, Any] = {
                "id": new_id("task"),
                "goal": cleaned_goal,
                "mode": execution_mode.value,
                "provider_id": provider_id,
                "provider_label": caps.display_name,
                "provider_revision": self._provider_revision[provider_id],
                "provider_model": state["model"] or caps.default_model,
                "driver_id": "sandbox" if private_sandbox else self.driver.capabilities().id,
                "remote_desktop": remote_desktop,
                "status": TaskStatus.QUEUED.value,
                "version": 0,
                "created_at": now,
                "updated_at": now,
                "verification": VerificationStatus.UNVERIFIED.value,
                "summary": "",
                "plan_summary": "",
                "current_step": 0,
                "checkpoint": None,
                "can_recover": False,
                "recovery_count": 0,
                "total_steps": 0,
                "plan": [],
                "pending_approval": None,
                "workflow": _workflow,
                "error_code": None,
                "error_message": None,
                "result_summary": "",
            }
            if visual:
                task["capsule_vision"] = True
                if vision_apps:
                    task.update(vision_apps=vision_apps, vision_rounds=0, vision_retries=0)
            if _revision:
                task["revision"] = _revision
            self.repo.save_task(task)
            self._revision_source = None
            self.repo.append_event(
                task["id"],
                "task.created",
                {
                    "mode": execution_mode.value,
                    "provider_id": provider_id,
                    "provider_model": task["provider_model"],
                    "driver_id": task["driver_id"],
                    "goal_preview": cleaned_goal[:160],
                },
            )
            if private_sandbox:
                self._private_sandboxes[task["id"]] = SandboxDriver()
            self._start_worker_locked(task["id"], resume=False)
            return task

    def revise_task(self, task_id: str, *, goal: str, expected_version: int, reviewed_input: bool = False,
                    vision_revision: int | None = None, vision_apps: list[str] | None = None) -> dict[str, Any]:
        """Start a new plan only after the original was stopped. Never copy approvals."""
        with self._lock:
            source = self._require_task_locked(task_id)
            if type(expected_version) is not int or type(reviewed_input) is not bool:
                raise AppError("INVALID_REVISION", "改口必须提供已停止任务的版本。", status=422)
            self._check_version(source, expected_version)
            if (self._revision_source != task_id or source["status"] != "stopped" or not source.get("can_revise")
                    or source["driver_id"] != self.driver.capabilities().id
                    or source["provider_revision"] != self._provider_revision[source["provider_id"]]
                    or self.repo.unfinished_tasks()):
                raise AppError("REVISION_STALE", "改口上下文已变化，请核对现场后新建任务。", status=409)
            if task_id in self._sessions:
                raise AppError("REVISION_BUSY", "正在停止原任务，请稍后再提交改口。", status=409)
            if source.get("vision_apps") or vision_apps is not None:
                if (not isinstance(vision_apps, list) or not vision_apps
                        or any(a not in source.get("vision_apps", []) for a in vision_apps)):
                    raise AppError("INVALID_VISION_SCOPE", "改口须重新确认原应用范围或缩小范围。", status=403)
            if source.get("revision_review_required"):
                if not reviewed_input:
                    raise AppError("REVISION_REVIEW_REQUIRED", "请先核对记事本中已写入的内容。", status=409)
                self.driver.validate_interrupted_input(goal, source["plan"][source["current_step"]])
            done = source["plan"][:source["current_step"]]
            cp = source.get("checkpoint") or {}
            if done and (self._last_shared_task != task_id or not cp.get("verified")
                         or cp.get("prefix_digest") != checkpoints.prefix_digest(source)
                         or any(s["state"] != "done" or s["verification"] != "verified" for s in done)):
                raise AppError("REVISION_UNVERIFIED", "已执行动作尚未全部验证，请核对现场。", status=409)
            prior = list((source.get("revision") or {}).get("verified_steps", []))
            prior.extend({key: step[key] for key in ("action", "source_app", "decision", "rule_id", "verification",
                                                     "source_alias") if key in step}
                         for step in done)
            if len(prior) >= MAX_TASK_STEPS:
                raise AppError("STEP_BUDGET_EXCEEDED", "任务已达到总步数上限。", status=409)
            revised = self.create_task(goal=goal, mode=source["mode"], provider_id=source["provider_id"],
                                       vision_revision=vision_revision, vision_apps=vision_apps,
                                       _revision={"source_task_id": task_id, "verified_steps": prior})
            self.repo.append_event(task_id, "task.revised", {"next_task_id": revised["id"],
                                                             "reviewed_input": bool(source.get("revision_review_required"))})
            self.repo.append_event(revised["id"], "task.revision_started",
                                   {"source_task_id": task_id, "verified_steps": len(prior)})
            return revised

    def pause_task(self, task_id: str, expected_version: int | None = None) -> dict[str, Any]:
        with self._lock:
            task = self._require_task_locked(task_id)
            self._check_version(task, expected_version)
            if task["status"] == TaskStatus.PAUSED.value:
                return task
            if task["status"] not in {
                TaskStatus.PLANNING.value,
                TaskStatus.RUNNING.value,
            }:
                raise AppError("TASK_NOT_RUNNING", "只有规划中或运行中的任务可以暂停；排队任务请等待或停止。", status=409)
            session = self._sessions.get(task_id)
            if session is not None:
                session.request_pause()
            task["status"] = TaskStatus.PAUSED.value
            self._persist_locked(task)
            self.repo.append_event(task_id, "task.paused", {"step_seq": task["current_step"]})
            return task

    def _interrupt_active_task(self, by: str) -> str | None:
        """Pause the running session for a voice/hotkey interrupt (ADR 0030).

        Never starts, approves, submits or executes anything; it only requests
        the active ``_TaskSession`` to pause and records the interrupt so the
        user can correct the goal.  Returns the task id, or ``None`` when there
        is nothing running to interrupt.
        """
        with self._lock:
            for task_id, session in list(self._sessions.items()):
                task = self.repo.get_task(task_id)
                if not task:
                    continue
                if task["status"] not in {TaskStatus.PLANNING.value, TaskStatus.RUNNING.value}:
                    continue
                session.request_pause()
                task["status"] = TaskStatus.PAUSED.value
                self._persist_locked(task)
                self.repo.append_event(task_id, "task.interrupted", {"by": by, "step_seq": task["current_step"]})
                return task_id
        return None

    def resume_task(self, task_id: str, expected_version: int | None = None) -> dict[str, Any]:
        with self._lock:
            task = self._require_task_locked(task_id)
            self._check_version(task, expected_version)
            if task["status"] != TaskStatus.PAUSED.value:
                raise AppError("TASK_NOT_PAUSED", "只有已暂停的任务可以继续。", status=409)
            session = self._sessions.get(task_id)
            if session is None:
                raise AppError("TASK_NOT_RESUMABLE", "任务执行线程已不在，无法继续；请停止后重新发起。", status=409)
            session.clear_pause()
            task["status"] = (
                TaskStatus.RUNNING.value if task["plan"] else TaskStatus.PLANNING.value
            )
            self._persist_locked(task)
            self.repo.append_event(task_id, "task.resumed", {"step_seq": task["current_step"]})
            return task

    def _invalidate_recovery_locked(self, reason: str) -> None:
        if not self._recovery_id:
            return
        task = self.repo.get_task(self._recovery_id)
        self._recovery_id = None
        if task and task.get("can_recover"):
            task["can_recover"] = False
            self._persist_locked(task)
            self.repo.append_event(task["id"], "checkpoint.invalidated", {"reason": reason})

    def recover_task(self, task_id: str, expected_version: int | None = None) -> dict[str, Any]:
        """Authorize one new planning attempt. Never retry an execution call."""
        with self._lock:
            task = self._require_task_locked(task_id)
            if type(expected_version) is not int:
                raise AppError("TASK_VERSION_CONFLICT", "恢复必须指定当前任务版本。", status=409)
            self._check_version(task, expected_version)
            cp = task.get("checkpoint")
            if (self._recovery_id != task_id or not task.get("can_recover")
                    or task["status"] != TaskStatus.FAILED or task["recovery_count"] >= MAX_RECOVERIES
                    or not cp or not cp["verified"] or cp["next_step"] != task["current_step"]
                    or task["pending_approval"] or task["mode"] != ExecutionMode.ACT):
                raise AppError("TASK_NOT_RECOVERABLE", "该任务没有可恢复的检查点。", status=409)
            if (self._last_shared_task != task_id or checkpoints.prefix_digest(task) != cp["prefix_digest"]
                    or self._provider_revision[task["provider_id"]] != task["provider_revision"]):
                self._invalidate_recovery_locked("context_changed")
                raise AppError("CHECKPOINT_CHANGED", "任务或模型配置已变化，请重新发起任务。", status=409)
            if len(self.repo.unfinished_tasks()) >= MAX_ACTIVE_TASKS:
                raise AppError("RATE_LIMITED", "活跃任务已达上限。", status=429)
            self._recovery_id = None
            task.update(status=TaskStatus.QUEUED.value, recovery_count=int(task["recovery_count"]) + 1, can_recover=False,
                        error_code=None, error_message=None, result_summary="", pending_approval=None)
            task["plan"] = task["plan"][:task["current_step"]]
            task["total_steps"] = task["current_step"]
            self._persist_locked(task)
            self.repo.append_event(task_id, "checkpoint.recovery_requested", {"next_step": task["current_step"]})
            self._start_worker_locked(task_id, resume=False)
            return task

    # ------------------------------------------------- checkpoints & workflows
    def list_checkpoints(self) -> list[dict[str, Any]]:
        """Checkpoint summaries for tasks that have one (read-only view)."""
        with self._lock:
            out = []
            for task in self.repo.list_tasks(limit=200):
                cp = task.get("checkpoint")
                if cp:
                    out.append({
                        "task_id": task["id"], "status": task["status"],
                        "goal_preview": task["goal"][:80],
                        "can_recover": bool(task.get("can_recover")),
                        "recovery_count": int(task.get("recovery_count", 0)),
                        "checkpoint": {k: cp.get(k) for k in (
                            "next_step", "segment_index", "completed_steps",
                            "verified_steps", "remaining_step_budget", "verified",
                            "app", "observed_at")},
                    })
            return out

    def compile_workflow(self, task_id: str, name: str) -> dict[str, Any]:
        with self._lock:
            task = self._require_task_locked(task_id)
            template = workflow_templates.compile_template(task, name)
            self.repo.save_workflow_template(template)
            self.repo.append_event(task_id, "workflow.compiled",
                                   {"template_id": template["id"], "name": template["name"],
                                    "steps": len(template["steps"])})
            return template

    def list_workflows(self) -> list[dict[str, Any]]:
        return self.repo.list_workflow_templates()

    def delete_workflow(self, template_id: str) -> dict[str, Any]:
        if not self.repo.delete_workflow_template(template_id):
            raise AppError("WORKFLOW_NOT_FOUND", "工作流模板不存在。", status=404)
        return {"deleted": template_id}

    def replay_workflow(self, template_id: str, params: dict[str, Any] | None = None,
                        mode: str = "act") -> dict[str, Any]:
        """Replay through the same pipeline: policy re-graded, approvals fresh."""
        template = self.repo.get_workflow_template(template_id)
        if template is None:
            raise AppError("WORKFLOW_NOT_FOUND", "工作流模板不存在。", status=404)
        steps = workflow_templates.render_steps(template, params)
        return self.create_task(
            goal=f"工作流回放：{template['name']}",
            mode=mode,
            provider_id="demo",
            _workflow={"template_id": template["id"], "name": template["name"], "steps": steps},
        )

    @staticmethod
    def _workflow_segment(task: dict[str, Any], offset: int) -> Plan:
        steps = task["workflow"]["steps"]
        chunk = steps[offset:offset + MAX_PLAN_STEPS]
        return Plan(
            summary=f"工作流「{task['workflow']['name']}」第 {offset // MAX_PLAN_STEPS + 1} 段（回放仍逐次审批）。",
            steps=tuple(
                PlanStep(item["title"], Action.from_dict(item["action"]).normalized())
                for item in chunk
            ),
            replan=offset + len(chunk) < len(steps),
        )

    def stop_task(self, task_id: str, expected_version: int | None = None) -> dict[str, Any]:
        with self._lock:
            task = self._require_task_locked(task_id)
            self._check_version(task, expected_version)
            if task.get("can_recover"):
                self._invalidate_recovery_locked("stop")
                return self._require_task_locked(task_id)
            if task["status"] in {s.value for s in TERMINAL_STATUSES}:
                return task
            session = self._sessions.get(task_id)
            if session is not None:
                session.stop()
            self._stop_task_locked(task, by="user", summary="任务已由用户停止；后续动作不会执行。")
            return task

    def emergency_stop(self, *, by: str = "emergency_hotkey") -> dict[str, Any]:
        """Stop every active task now (deny-only: never starts, resumes or approves).

        Called from the global emergency-stop hotkey outside the HTTP API, so
        it takes no expected_version and never fails when nothing is active.
        Every session's stop_event is set before any task row is rewritten so
        in-flight input stops at its next event check.
        """

        if self.stream:
            self.stream.stop()
        self.watch.stop(by=by)
        if getattr(self.driver, "capsule_input", False):
            self.driver.clear_highlight()
        with self._lock:
            tasks = self.repo.unfinished_tasks()
            for task in tasks:
                session = self._sessions.get(task["id"])
                if session is not None:
                    session.stop()
            self._invalidate_recovery_locked("emergency_stop")
            stopped_ids: list[str] = []
            for task in tasks:
                self._stop_task_locked(
                    task,
                    by=by,
                    summary="已触发紧急停止：所有活跃任务已立即停止，后续动作不会执行。",
                )
                stopped_ids.append(task["id"])
            self._last_emergency_stop_at = isoformat()
            self._emergency_stop_count += 1
            return {
                "by": by,
                "triggered_at": self._last_emergency_stop_at,
                "stopped_count": len(stopped_ids),
                "stopped_task_ids": stopped_ids,
            }

    def attach_emergency_hotkey(self, controller: Any | None) -> None:
        """Attach the global hotkey controller so system_info reports it and shutdown releases it."""

        with self._lock:
            self._emergency_hotkey = controller

    def attach_summon_hotkey(self, controller: Any | None) -> None:
        """Attach the summon hotkey controller so system_info reports it (read-only)."""

        with self._lock:
            self._summon_hotkey = controller

    def summon_hotkey_info(self) -> dict[str, Any]:
        controller = self._summon_hotkey
        if controller is not None:
            status = dict(controller.status())
        else:
            status = {
                "supported": hotkey_supported(),
                "enabled": False,
                "hotkey": None,
                "hotkey_label": None,
                "trigger_count": 0,
                "last_triggered_at": None,
                "error_code": None,
                "error_message": None,
            }
        status["default_hotkey"] = DEFAULT_SUMMON_HOTKEY
        return status

    def emergency_stop_info(self) -> dict[str, Any]:
        controller = self._emergency_hotkey
        if controller is not None:
            status = dict(controller.status())
        else:
            status = {
                "supported": hotkey_supported(),
                "enabled": False,
                "hotkey": None,
                "hotkey_label": None,
                "trigger_count": 0,
                "last_triggered_at": None,
                "error_code": None,
                "error_message": None,
            }
        status["default_hotkey"] = DEFAULT_HOTKEY
        status["last_emergency_stop_at"] = self._last_emergency_stop_at
        status["emergency_stop_count"] = self._emergency_stop_count
        return status

    # ------------------------------------------------------------- clipboard
    @staticmethod
    def _as_approval_ref(approval: Any, *, granted: bool = False) -> ApprovalRef | None:
        if isinstance(approval, ApprovalRef):
            return approval
        if approval is not None or granted:
            reference = approval if isinstance(approval, str) else ""
            return ApprovalRef(granted=True, reference=reference)
        return None

    def clipboard_read(self, *, approval: Any = None) -> dict[str, Any]:
        """Controlled clipboard read (ADR 0027): returns only length/category."""

        result = self.clipboard.read(approval=self._as_approval_ref(approval))
        return result.public_dict()

    def clipboard_write(self, content: Any, *, approved: bool = False, approval: Any = None) -> dict[str, Any]:
        """Controlled clipboard write (ADR 0027): external effect, per-write approval."""

        ref = self._as_approval_ref(approval, granted=approved)
        result = self.clipboard.write(content, approval=ref)
        return result.to_dict()

    def _stop_task_locked(self, task: dict[str, Any], *, by: str, summary: str) -> None:
        # Reserve the source while a capsule input is stopping. Only a confirmed
        # interruption may become revisable, and only after manual review.
        stopping_input = getattr(self.driver, "capsule_input", False) and not task.get("capsule_vision") and any(
            step["state"] == "running" and step["action"]["type"] == "type_text"
            and step["source_app"].lower() == "notepad.exe" and "notepad" in self.driver.allowed_apps
            for step in task["plan"])
        if stopping_input:
            task["input_stopping"] = True
        task["can_revise"] = (
            task["mode"] == "act" and not task.get("workflow") and not task.get("remote_desktop")
            and task["id"] not in self._private_sandboxes
            and not any(step["state"] == "failed" or
                        (step["state"] == "running" and step["action"]["type"] != "wait")
                        for step in task["plan"])
            and (not task["current_step"] or bool((task.get("checkpoint") or {}).get("verified")))
        )
        self._revision_source = task["id"] if task["can_revise"] or stopping_input else None
        task["status"] = TaskStatus.STOPPED.value
        task["pending_approval"] = None
        self._approval_frames.pop(task["id"], None)
        task["verification"] = VerificationStatus.UNVERIFIED.value
        task["result_summary"] = summary
        task["updated_at"] = isoformat()
        for step in task.get("plan", []):
            if step["state"] in {
                StepState.WAITING_APPROVAL.value,
                StepState.APPROVED_ONCE.value,
            }:
                step["state"] = StepState.PENDING.value
                step["approval"] = None
                step["result_summary"] = "任务已停止，动作未执行。"
        self._persist_locked(task)
        self.repo.append_event(
            task["id"],
            "task.stopped",
            {"step_seq": task["current_step"], "by": by},
        )

    def resolve_approval(
        self,
        task_id: str,
        *,
        step_seq: int,
        action_hash_value: str,
        decision: str,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        if decision not in {"approve_once", "reject"}:
            raise AppError("INVALID_DECISION", "decision 必须是 approve_once 或 reject。", status=422)
        if isinstance(step_seq, bool) or not isinstance(step_seq, int):
            raise AppError("INVALID_APPROVAL", "step_seq 必须是整数。", status=422)
        if not isinstance(action_hash_value, str) or len(action_hash_value) != 64:
            raise AppError("INVALID_APPROVAL", "action_hash 必须是 64 位十六进制摘要。", status=422)
        with self._lock:
            task = self._require_task_locked(task_id)
            self._check_version(task, expected_version)
            if task["status"] != TaskStatus.WAITING_APPROVAL.value or not task.get("pending_approval"):
                raise AppError("NO_PENDING_APPROVAL", "该任务当前没有等待中的审批。", status=409)
            pending = task["pending_approval"]
            plan = task.get("plan", [])
            if step_seq < 0 or step_seq >= len(plan):
                raise AppError("ACTION_HASH_MISMATCH", "审批步骤不存在或已变化。", status=409)
            step = plan[step_seq]
            if pending.get("step_seq") != step_seq:
                raise AppError("ACTION_HASH_MISMATCH", "审批步骤与当前等待动作不一致。", status=409)
            try:
                action = Action.from_dict(step["action"])
            except AppError as exc:
                raise AppError("ACTION_HASH_MISMATCH", "待审批动作已无法通过校验。", status=409) from exc
            recomputed_hash = self._approval_hash(task, step_seq, action)
            if pending.get("action_hash") != action_hash_value or recomputed_hash != action_hash_value:
                raise AppError("ACTION_HASH_MISMATCH", "审批绑定的动作哈希不匹配，已拒绝执行。", status=409)

            if parse_iso(pending["expires_at"]) <= utc_now():
                self.repo.append_event(
                    task_id,
                    "approval.resolved",
                    {"step_seq": step_seq, "decision": "expired", "action_hash": action_hash_value},
                )
                self._fail_task_locked(
                    task,
                    "APPROVAL_EXPIRED",
                    "审批已过期，任务已安全失败；未执行该动作。",
                    step_seq=step_seq,
                )
                raise AppError("APPROVAL_EXPIRED", "审批已过期，任务已安全失败。", status=409)

            if decision == "reject":
                step["state"] = StepState.REJECTED.value
                step["error_code"] = "APPROVAL_REJECTED"
                step["result_summary"] = "用户拒绝执行该动作。"
                step["approval"] = None
                task["pending_approval"] = None
                self._approval_frames.pop(task_id, None)
                self.repo.append_event(
                    task_id,
                    "approval.resolved",
                    {"step_seq": step_seq, "decision": "reject", "action_hash": action_hash_value},
                )
                self._fail_task_locked(
                    task,
                    "APPROVAL_REJECTED",
                    "用户拒绝执行需要审批的动作，任务已停止进一步执行。",
                    step_seq=step_seq,
                )
                return task

            step["state"] = StepState.APPROVED_ONCE.value
            step["approval"] = {
                "action_hash": action_hash_value,
                "expires_at": pending["expires_at"],
                "approved_at": isoformat(),
                "consumed": False,
            }
            task["pending_approval"] = None
            task["status"] = TaskStatus.RUNNING.value
            self._approval_frames.pop(task_id, None)
            self._persist_locked(task)
            self.repo.append_event(
                task_id,
                "approval.resolved",
                {"step_seq": step_seq, "decision": "approve_once", "action_hash": action_hash_value},
            )
            self._start_worker_locked(task_id, resume=True)
            return task

    # -------------------------------------------------------------- internals
    @staticmethod
    def _approval_hash(task, index, action):
        digest = action_hash(task["id"], index, action)
        if task.get("capsule_vision"):
            step = task["plan"][index]
            binding = {"action_hash": digest, "frame": step.get("target_frame")}
            if task.get("vision_apps"):
                binding.update(apps=task["vision_apps"], round=task["vision_rounds"],
                               replan=task["replan"], effect=step.get("expected_effect"))
            return sha256_hex(canonical_json(binding))
        return digest

    def _require_task_locked(self, task_id: str) -> dict[str, Any]:
        task = self.repo.get_task(task_id)
        if task is None:
            raise AppError("TASK_NOT_FOUND", "任务不存在。", status=404)
        return task

    def _check_version(self, task: dict[str, Any], expected_version: int | None) -> None:
        if expected_version is None:
            return
        if isinstance(expected_version, bool) or not isinstance(expected_version, int):
            raise AppError("TASK_VERSION_CONFLICT", "expected_version 必须是整数。", status=409)
        if expected_version != task["version"]:
            raise AppError(
                "TASK_VERSION_CONFLICT",
                "任务状态已变化，请刷新后再试。",
                status=409,
                details={"current_version": task["version"]},
            )

    def _persist_locked(self, task: dict[str, Any], *, bump: bool = True) -> None:
        if bump:
            task["version"] = int(task.get("version", 0)) + 1
        task["updated_at"] = isoformat()
        self.repo.save_task(task)
        if task["status"] in TERMINAL_STATUSES:
            self._private_sandboxes.pop(task["id"], None)

    def _task_summary(self, task: dict[str, Any]) -> dict[str, Any]:
        return {
            key: task[key]
            for key in (
                "id",
                "goal",
                "mode",
                "provider_id",
                "provider_label",
                "driver_id",
                "status",
                "version",
                "verification",
                "created_at",
                "updated_at",
                "current_step",
                "total_steps",
                "error_code",
                "result_summary",
            )
        }

    def _sweep_expired_locked(self) -> None:
        now = utc_now()
        for task in self.repo.unfinished_tasks():
            if task["status"] != TaskStatus.WAITING_APPROVAL.value:
                continue
            pending = task.get("pending_approval") or {}
            expires_at = pending.get("expires_at")
            if not expires_at:
                continue
            try:
                expired = parse_iso(expires_at) <= now
            except ValueError:
                expired = True
            if not expired:
                continue
            step_seq = int(pending.get("step_seq", -1))
            self.repo.append_event(
                task["id"],
                "approval.resolved",
                {
                    "step_seq": step_seq,
                    "decision": "expired",
                    "action_hash": pending.get("action_hash"),
                },
            )
            self._fail_task_locked(
                task,
                "APPROVAL_EXPIRED",
                "审批已过期，任务已安全失败；未执行该动作。",
                step_seq=step_seq,
            )

    def _fail_task_locked(
        self,
        task: dict[str, Any],
        code: str,
        message: str,
        *,
        step_seq: int | None = None,
    ) -> dict[str, Any]:
        if task["status"] in {s.value for s in TERMINAL_STATUSES}:
            return task
        task["status"] = TaskStatus.FAILED.value
        task["verification"] = VerificationStatus.UNVERIFIED.value
        task["pending_approval"] = None
        self._approval_frames.pop(task["id"], None)
        task["error_code"] = code
        task["error_message"] = message
        task["result_summary"] = message
        if step_seq is not None and 0 <= step_seq < len(task.get("plan", [])):
            step = task["plan"][step_seq]
            if step["state"] not in {StepState.DONE.value, StepState.REJECTED.value}:
                step["state"] = StepState.FAILED.value
                step["error_code"] = code
                step["result_summary"] = message
        self._persist_locked(task)
        self.repo.append_event(
            task["id"],
            "task.failed",
            {"error_code": code, "error_message": message, "step_seq": step_seq},
        )
        return task

    def _start_worker_locked(self, task_id: str, *, resume: bool) -> None:
        session = _TaskSession(driver=self._private_sandboxes.get(task_id, self.driver))
        self._sessions[task_id] = session
        thread = threading.Thread(
            target=self._worker_entry,
            args=(task_id, session, resume),
            name=f"handrail-{task_id[-6:]}",
            daemon=True,
        )
        self._threads.add(thread)
        thread.start()

    def _worker_entry(self, task_id: str, session: _TaskSession, resume: bool) -> None:
        try:
            with self._exec_lock:
                self._run(task_id, session, resume)
        except _Stopped:
            pass
        except AppError as exc:
            self._fail_if_active(task_id, exc.code, exc.message)
        except Exception:  # pragma: no cover - defensive containment
            logger.exception("Unexpected task worker failure for %s", task_id)
            self._fail_if_active(task_id, "INTERNAL_ERROR", "内部错误，任务已安全失败。")
        finally:
            with self._lock:
                if self._sessions.get(task_id) is session:
                    self._sessions.pop(task_id, None)
            with self._lock:
                self._threads.discard(threading.current_thread())

    def _fail_if_active(self, task_id: str, code: str, message: str) -> None:
        with self._lock:
            task = self.repo.get_task(task_id)
            if task is None or task["status"] in {s.value for s in TERMINAL_STATUSES}:
                return
            # A driver/provider exception can escape while a step is running;
            # record that step as failed too so the audit trail never shows a
            # running step inside a failed task.
            step_seq = None
            for step in task.get("plan", []):
                if step.get("state") == StepState.RUNNING.value:
                    step_seq = int(step.get("index", 0))
                    break
            self._fail_task_locked(task, code, message, step_seq=step_seq)

    def _checkpoint(self, task_id: str, session: _TaskSession) -> None:
        while True:
            if session.stop_event.is_set():
                raise _Stopped
            with self._lock:
                task = self.repo.get_task(task_id)
                if task is None:
                    raise _Stopped
                if task["status"] in {
                    TaskStatus.STOPPED.value,
                    TaskStatus.FAILED.value,
                    TaskStatus.COMPLETED.value,
                }:
                    raise _Stopped
                is_paused = session.pause_requested or task["status"] == TaskStatus.PAUSED.value
            if not is_paused:
                return
            with session.cond:
                if session.stop_event.is_set():
                    raise _Stopped
                session.cond.wait(timeout=0.2)

    def _run(self, task_id: str, session: _TaskSession, resume: bool) -> None:
        with self._lock:
            task = self.repo.get_task(task_id)
            if task is None or task["status"] in {s.value for s in TERMINAL_STATUSES}:
                return
            if session.stop_event.is_set():
                return
            if not resume:
                if task["status"] != TaskStatus.QUEUED.value:
                    return
                task["status"] = TaskStatus.PLANNING.value
                self._persist_locked(task)
                self.repo.append_event(
                    task_id,
                    "task.planning",
                    {"provider_id": task["provider_id"], "driver_id": task["driver_id"]},
                )
            elif task["status"] not in (TaskStatus.RUNNING.value, TaskStatus.PAUSED.value):
                return
            if task["provider_revision"] != self._provider_revision[task["provider_id"]]:
                raise AppError("PROVIDER_CHANGED", "模型配置已更改，请重新发起任务。")
            provider = self._provider_locked(task["provider_id"])

        if not resume:
            ready = self._plan(task_id, session, provider)
            if not ready:
                return
        self._execute(task_id, session, provider)

    def _plan(self, task_id: str, session: _TaskSession, provider: ModelProvider,
              observation: Observation | None = None, *, retry_window: dict | None = None) -> bool:
        session.vision_window = retry_window
        while True:
            try:
                return self._plan_once(task_id, session, provider, observation)
            except AppError as exc:
                if (exc.code not in RETRYABLE_VISION_PLANS or not session.vision_window
                        or not self._retry_vision(task_id, session, exc.code)):
                    raise
                observation = None

    def _retry_vision(self, task_id: str, session: _TaskSession, code: str) -> bool:
        """Drop a failed proposal, never a dispatched action. Require a fresh approval."""
        self._checkpoint(task_id, session)
        with self._lock:
            task = self._require_task_locked(task_id)
            if (session.stop_event.is_set() or task["status"] in TERMINAL_STATUSES
                    or not task.get("vision_apps") or task["vision_retries"] >= MAX_VISION_RETRIES
                    or task["vision_rounds"] >= MAX_VISION_FRAMES_PER_TASK
                    or task["provider_revision"] != self._provider_revision[task["provider_id"]]):
                return False
            index = task["current_step"]
            if index and not (task.get("checkpoint") or {}).get("verified"):
                return False
            if index < len(task["plan"]):
                if task["plan"][index]["state"] != "running":
                    return False
                self.repo.append_event(task_id, "action.completed", {
                    "step_seq": index, "executed": False, "verified": False, "error_code": code,
                    "summary": "执行前现场发生变化，旧审批已作废。", "approval_used": True,
                })
                task["plan"] = task["plan"][:index]
                task["total_steps"] = index
            self._approval_frames.pop(task_id, None)
            task["vision_retries"] += 1
            task["vision_failure"] = code
            self._persist_locked(task)
            self.repo.append_event(task_id, "vision.retry", {
                "step_seq": index, "reason": code, "attempt": task["vision_retries"],
            })
        if session.stop_event.wait(0.3):
            raise _Stopped
        return True

    def _plan_once(self, task_id: str, session: _TaskSession, provider: ModelProvider,
                   observation: Observation | None) -> bool:
        self._checkpoint(task_id, session)
        with self._lock:
            task = self.repo.get_task(task_id)
            if task is None or task["status"] in {s.value for s in TERMINAL_STATUSES}:
                raise _Stopped
            goal = task["goal"]
            mode = ExecutionMode(task["mode"])

            offset = task["current_step"]
            completed = task["plan"][:offset]
            if session.driver is self.driver:
                if offset and self._last_shared_task != task_id:
                    raise AppError("CHECKPOINT_CHANGED", "另一任务已使用此驱动。")
                if self._recovery_id and self._recovery_id != task_id:
                    self._invalidate_recovery_locked("driver_in_use")
                if not isinstance(self.driver, SandboxDriver) or mode == ExecutionMode.ACT:
                    self._last_shared_task = task_id
        visual = task.get("capsule_vision", False)
        scope = task.get("vision_apps")
        if observation is None:
            observation = session.driver.observe_visual(goal, scope or ()) if visual else session.driver.observe(goal)
            if offset and not session.vision_window and checkpoints.frame_digest(observation) != task["checkpoint"]["frame_digest"]:
                raise AppError("CHECKPOINT_CHANGED", "窗口、控件或应用状态与检查点不一致，未恢复执行。")
        if scope:
            session.driver.validate_visual_observation(observation, scope)
            window = self._frame_window_binding(observation)
            if not window or (session.vision_window and window != session.vision_window):
                raise AppError("TARGET_WINDOW_CHANGED", "重规划期间目标窗口已改变。", status=409)
            session.vision_window = window
            if task["vision_rounds"] >= MAX_VISION_FRAMES_PER_TASK:
                raise AppError("FRAME_BUDGET_EXHAUSTED", "已达到本次授权的截图发送上限。")
        session.driver.bind_plan(observation)
        # Privacy mask blanks only the planning copy; driver identity binding
        # above is untouched and approval/policy semantics do not change.
        observation, mask_detail = apply_mask_to_observation(observation, self.mask_config)
        self.audit_mask_decision(mask_detail, surface="observation", task_id=task_id)
        # Only this ephemeral planning copy carries OCR text and (ADR 0017) an
        # in-memory screenshot frame. Never put them in checkpoints, audit
        # payloads, SQLite, exports or the normal task response; only bounded
        # frame metadata (hash/bytes/size) goes to the event below.
        vision = self.vision
        ocr_allowed = bool(
            vision and vision.context and task["provider_id"] != "demo"
            and mask_detail["decision"] == "allow"
            and observation.app.lower() in vision.apps and session.driver is self.driver
        )
        vision_on = bool(vision is not None and getattr(vision, "vision", False) is True)
        frame_meta: dict[str, Any] | None = None
        frame_allowed = False
        if vision_on:
            if task["provider_id"] == "demo" or task.get("workflow") or task.get("remote_desktop"):
                frame_meta = {"attached": False, "reason": "NOT_APPLICABLE"}
            elif getattr(provider.caps, "supports_image_input", False) is not True:
                frame_meta = {"attached": False, "reason": "PROVIDER_UNSUPPORTED"}
            elif mask_detail["decision"] != "allow":
                # 隐私遮罩先于采集：deny / mask_all 一律不截图（fail-closed）。
                frame_meta = {"attached": False, "reason": "MASKED"}
            elif observation.app.lower() not in vision.apps:
                frame_meta = {"attached": False, "reason": "APP_NOT_AUTHORIZED"}
            elif session.driver is not self.driver:
                frame_meta = {"attached": False, "reason": "SHARED_DRIVER_REQUIRED"}
            elif self._vision_frames_used(task_id) >= MAX_VISION_FRAMES_PER_TASK:
                frame_meta = {"attached": False, "reason": "FRAME_BUDGET_EXHAUSTED"}
            else:
                frame_allowed = True
        frames: tuple[VisionFrame, ...] = ()
        ocr_scan_text = ""
        if ocr_allowed or frame_allowed:
            self._checkpoint(task_id, session)
            try:
                result = vision.capture(
                    ocr=ocr_allowed or (frame_allowed and not visual),
                    preview=frame_allowed,
                    expected=observation.state["window"],
                )
            except AppError as exc:
                if ocr_allowed or visual:
                    raise
                # 视觉截图失败/超时/窗口变化一律降级为无图规划，不失败任务（ADR 0017）。
                result = None
                frame_meta = {"attached": False, "reason": exc.code}
            if result is not None:
                ocr_text = result.get("text") if isinstance(result.get("text"), str) else ""
                if ocr_allowed:
                    if result["status"] == "unavailable":
                        raise AppError("OCR_UNAVAILABLE", "Windows 本地 OCR 不可用，请检查语言包。", status=503)
                    observation = replace(
                        observation,
                        state={**observation.state, "ocr_text": ocr_text},
                        untrusted_content=observation.untrusted_content + "\n" + ocr_text,
                    )
                elif frame_allowed and ocr_text:
                    # 仅用于提示注入审计标记，不进入规划上下文（未开启 --ocr-context）。
                    ocr_scan_text = "\n" + ocr_text
                if frame_allowed:
                    frame, reason = build_vision_frame(result, app=observation.app)
                    if frame is None:
                        frame_meta = {"attached": False, "reason": reason}
                    else:
                        frames = (frame,)
                        frame_meta = {"attached": True, **frame.metadata()}
        injection_flags = scan_untrusted_text(observation.untrusted_content + ocr_scan_text)
        with self._lock:
            if session.stop_event.is_set():
                raise _Stopped
            if task["provider_revision"] != self._provider_revision[task["provider_id"]]:
                raise AppError("PROVIDER_CHANGED", "模型配置已更改，请重新发起任务。")
            if scope and frames:
                task = self._require_task_locked(task_id)
                task["vision_rounds"] += 1
                self._persist_locked(task)
            self.repo.append_event(
                task_id,
                "observation.captured",
                {
                    "driver_id": observation.driver_id,
                    "app": observation.app if not task.get("remote_desktop") or offset else "desktop",
                    "step_seq": offset,
                    "summary": observation.summary if not offset and not task.get("remote_desktop") else "已复核目标状态。",
                    "element_count": len(observation.elements),
                    "ocr_characters": len((observation.state or {}).get("ocr_text", "")),
                    "injection_flags": injection_flags,
                    "mask_decision": mask_detail["decision"],
                    "vision_frame": frame_meta,
                },
            )

        self._checkpoint(task_id, session)
        try:
            prior = (task.get("revision") or {}).get("verified_steps", [])
            context = checkpoints.with_progress(observation, completed, prior)
            if frames:
                # 仅本次规划调用可见；不进入检查点、事件、导出或任务响应。
                context = replace(context, frames=frames)
            target_rect = None
            if visual:
                if not frames or not self._frame_window_binding(observation):
                    raise AppError("VISION_FRAME_UNAVAILABLE", "无法获得授权窗口画面，未向模型发送请求。", status=409)
                alias = session.driver.authorize_window(observation.state["window"])
                # Keep local window handles, process IDs and other authorized
                # applications out of the remote planner's request.
                actions = ["click_element", "click_at"]
                if alias == "notepad" or alias in session.driver.registered:
                    actions.append("type_text")
                state = {"capsule_mode": mode.value, "supported_actions": actions,
                         "element_count": len(context.elements)}
                if scope:
                    if alias not in scope:
                        raise AppError("APP_NOT_ALLOWED", "前台窗口不在本次连续规划范围内。", status=403)
                    if len(scope) > 1:
                        actions.append("open_app")
                    # Prior text and window identifiers stay local, including after a revision.
                    progress = [{"action": s["action"]["type"], "verification": s["verification"],
                                 "source": s.get("source_alias") if s.get("source_alias") in scope else None,
                                 "target_app": s["action"].get("app") if s["action"].get("app") in scope else None,
                                 "prior_goal": i < len(prior)}
                                for i, s in enumerate(prior + completed)]
                    if completed and completed[-1].get("expected_effect"):
                        progress[-1]["observed_effect"] = completed[-1]["expected_effect"]
                    state.update(vision_apps=scope, active_alias=alias, vision_round=task["vision_rounds"],
                                 remaining_frames=MAX_VISION_FRAMES_PER_TASK - task["vision_rounds"],
                                 progress=progress, last_failure=task.get("vision_failure", ""),
                                 last_result=progress[-1] if progress else {})
                context = replace(context, state=state)
                with self._lock:
                    if session.stop_event.is_set():
                        raise _Stopped
                    if task["provider_revision"] != self._provider_revision[task["provider_id"]]:
                        raise AppError("PROVIDER_CHANGED", "模型配置已变更，本次未发送画面。", status=409)
                plan = provider.plan(goal, context)
                self._checkpoint(task_id, session)
                if not plan.steps:
                    raise AppError("NO_VISUAL_TARGET", "模型未找到可操作的目标。请切到目标窗口或换个说法。", status=409)
                plan = session.driver.validate_visual_plan(plan, observation, mode, allowed_apps=scope or ())
                if scope:
                    action = plan.steps[0].action
                    if plan.replan and task["vision_rounds"] >= MAX_VISION_FRAMES_PER_TASK:
                        raise AppError("FRAME_BUDGET_EXHAUSTED", "当前步骤需要更多画面，已达到授权上限。")
                    if plan.replan and action.type in (ActionType.CLICK_AT, ActionType.CLICK_ELEMENT) and not plan.expected_effect:
                        raise AppError("VISION_EFFECT_REQUIRED", "中间点击步骤需要可复核的控件变化。")
                    if plan.expected_effect and not effect_possible(plan.expected_effect, observation):
                        raise AppError("VISION_EFFECT_INVALID", "当前控件状态与预期变化不符。")
                if mode == ExecutionMode.ACT:
                    target_rect = session.driver.preview_rect(observation, plan.steps[0].action)
            elif getattr(session.driver, "capsule_input", False):
                plan = session.driver.plan(goal, context, mode)
            elif task.get("workflow"):
                plan = self._workflow_segment(task, offset)
            elif task.get("remote_desktop"):
                plan = plan_windows(goal, context)
            else:
                plan = provider.plan(goal, context)
        except AppError as exc:
            if offset and not visual and exc.code in {"PROVIDER_TIMEOUT", "PROVIDER_RATE_LIMITED", "PROVIDER_UNAVAILABLE",
                                      "PROVIDER_UNREACHABLE"}:
                with self._lock:
                    task = self._require_task_locked(task_id)
                    if session.stop_event.is_set() or task["status"] == "stopped":
                        raise _Stopped
                    self._offer_recovery(task, session)
                    self._fail_task_locked(task, exc.code, exc.message)
                return False
            raise
        self._checkpoint(task_id, session)
        checkpoints.validate_segment(plan, prior + completed, observation.app, visual_alias=alias if scope else None)

        # 可选第二模型核验（ADR 0032）：默认关闭；仅在执行模式下、针对非硬性禁止
        # 动作调用 verify（在锁外调用，避免持有控制面锁执行第二模型请求）。
        crosscheck_map: dict[int, CrossCheckResult] = {}
        if self.crosscheck is not None and mode == ExecutionMode.ACT:
            crosscheck_map = self._crosscheck_plan(goal, plan, mode, start=offset)

        with self._lock:
            task = self.repo.get_task(task_id)
            if task is None or task["status"] in {s.value for s in TERMINAL_STATUSES}:
                raise _Stopped
            plan_steps: list[dict[str, Any]] = []
            decisions: list[PolicyDecision] = []
            if task["provider_revision"] != self._provider_revision[task["provider_id"]]:
                raise AppError("PROVIDER_CHANGED", "规划期间模型配置已更改。")
            window_binding = self._frame_window_binding(observation) if frames else None
            if frames and mode == ExecutionMode.ACT:
                self._approval_frames[task_id] = frames[0]
            else:
                self._approval_frames.pop(task_id, None)
            for index, item in enumerate(plan.steps, start=offset):
                action = item.action.normalized()
                if action.type == ActionType.CLICK_AT and not (frames and window_binding is not None):
                    # 坐标点击必须绑定随本次规划附带的授权窗口截图帧（ADR 0018）。
                    decision = PolicyDecision(
                        PolicyAction.PROHIBIT,
                        RiskLevel.REVERSIBLE_WRITE,
                        "policy.coordinate_requires_frame",
                        ("坐标点击只在随规划附带授权窗口截图帧时可用；当前没有可用帧，已拒绝。",),
                    )
                else:
                    decision = self._evaluate(task, session, action, mode)
                crosscheck_marker: dict[str, Any] | None = None
                divergence = crosscheck_map.get(index)
                if divergence is not None and not decision.prohibited:
                    decision = PolicyDecision(
                        PolicyAction.REQUIRE_APPROVAL,
                        decision.risk,
                        "approval.crosscheck_divergence",
                        (
                            f"第二模型核验分歧（{CROSSCHECK_DIVERGENCE}）："
                            f"{divergence.reason or '主模型结论未通过第二模型核验。'}",
                            *decision.reasons,
                        ),
                    )
                    crosscheck_marker = {
                        "diverged": True,
                        "code": CROSSCHECK_DIVERGENCE,
                        "reason": divergence.reason,
                    }
                decisions.append(decision)
                step_entry: dict[str, Any] = {
                    "index": index,
                    "source_app": observation.app,
                    "title": item.title,
                    "action": action.to_dict(),
                    "action_summary": action.describe(),
                    "risk": decision.risk.value,
                    "decision": decision.decision.value,
                    "rule_id": decision.rule_id,
                    "reasons": list(decision.reasons),
                    "state": StepState.PENDING.value,
                    "verification": VerificationStatus.UNVERIFIED.value,
                    "result_summary": "",
                    "error_code": None,
                    "executed_at": None,
                    "approval": None,
                }
                if crosscheck_marker is not None:
                    step_entry["crosscheck"] = crosscheck_marker
                if (visual or action.type == ActionType.CLICK_AT) and frames and window_binding is not None:
                    # 只存帧哈希与窗口身份（元数据），不存像素；执行前重新抓帧比对。
                    step_entry["target_frame"] = {"sha256": frames[0].sha256, "window": window_binding}
                    if target_rect:
                        step_entry["target_frame"]["target_rect"] = target_rect
                if scope:
                    step_entry.update(source_alias=alias, replan=plan.replan)
                    if plan.expected_effect:
                        step_entry["expected_effect"] = plan.expected_effect
                plan_steps.append(step_entry)
            task.pop("vision_failure", None)
            task["summary"] = plan.summary
            task["plan_summary"] = plan.summary
            task["plan"] = completed + plan_steps
            task["total_steps"] = len(task["plan"])
            task["segment_app"] = observation.app
            task["replan"] = plan.replan
            self._persist_locked(task)
            self.repo.append_event(
                task_id,
                "plan.replanned" if offset else "plan.created",
                {
                    "from_step": offset,
                    "replan": plan.replan,
                    "summary": plan.summary,
                    "step_count": len(plan_steps),
                    "steps": [
                        {
                            "index": step["index"],
                            "title": step["title"],
                            "action_summary": step["action_summary"],
                            "risk": step["risk"],
                            "decision": step["decision"],
                            "rule_id": step["rule_id"],
                        }
                        for step in plan_steps
                    ],
                },
            )
            for crosscheck_index in sorted(crosscheck_map):
                divergence = crosscheck_map[crosscheck_index]
                self.repo.append_event(
                    task_id,
                    "crosscheck.divergence",
                    {
                        "step_seq": crosscheck_index,
                        "code": CROSSCHECK_DIVERGENCE,
                        "reason": divergence.reason,
                    },
                )
            blocked = [
                (decision, step)
                for decision, step in zip(decisions, plan_steps)
                if decision.prohibited
            ]
            for decision, step in blocked:
                self.repo.append_event(
                    task_id,
                    "policy.blocked",
                    {
                        "step_seq": step["index"],
                        "title": step["title"],
                        "action_summary": step["action_summary"],
                        "risk": decision.risk.value,
                        "rule_id": decision.rule_id,
                        "reasons": list(decision.reasons),
                    },
                )

            if mode != ExecutionMode.ACT:
                if (not blocked and mask_detail["decision"] == "allow"
                        and getattr(session.driver, "capsule_input", False)):
                    session.driver.highlight(plan_steps[0]["action"] if plan_steps else {}, observation, "" if visual else goal)
                for step, decision in zip(plan_steps, decisions):
                    step["state"] = (
                        StepState.PLANNED.value
                        if mode == ExecutionMode.DRY_RUN
                        else StepState.GUIDE.value
                    )
                    step["result_summary"] = (
                        "演练模式：仅预览，未执行。"
                        if mode == ExecutionMode.DRY_RUN
                        else "指导模式：请用户自行按此步骤操作。"
                    )
                    if (not decision.prohibited and getattr(session.driver, "capsule_input", False)
                            and (visual or step["action"]["type"] == "click_element")):
                        step["result_summary"] = "只读定位，未点击或输入。切换窗口或 5 秒后取消高亮。"
                    elif decision.prohibited:
                        step["result_summary"] += " 该动作在“执行”模式下会被硬性拦截。"
                    elif decision.requires_approval:
                        step["result_summary"] += " 该动作在“执行”模式下需要逐次审批。"
                verification = (
                    VerificationStatus.DRY_RUN.value
                    if mode == ExecutionMode.DRY_RUN
                    else VerificationStatus.GUIDE_ONLY.value
                )
                blocked_note = (
                    f" 其中 {len(blocked)} 个动作在执行模式下会被硬性拦截。"
                    if blocked
                    else ""
                )
                task["status"] = TaskStatus.COMPLETED.value
                task["verification"] = verification
                task["result_summary"] = plan.summary if not plan_steps and getattr(session.driver, "capsule_input", False) else (
                    ("演练完成：已生成 " if mode == ExecutionMode.DRY_RUN else "指导已生成：共 ")
                    + f"{len(plan_steps)} 个步骤，未执行任何桌面动作。"
                    + blocked_note
                )
                self._persist_locked(task)
                self.repo.append_event(
                    task_id,
                    "task.completed",
                    {"verification": verification, "result_summary": task["result_summary"]},
                )
                return False

            if blocked:
                first_decision, first_step = blocked[0]
                message = (
                    f"第 {first_step['index'] + 1} 步「{first_step['title']}」命中硬性禁止策略："
                    f"{first_decision.reasons[0]}"
                )
                self._fail_task_locked(task, "POLICY_PROHIBITED", message, step_seq=first_step["index"])
                return False

            if not plan_steps:
                self._fail_task_locked(
                    task,
                    "NO_ACTIONABLE_PLAN",
                    plan.summary or "模型没有给出可执行步骤，未执行任何动作。",
                )
                return False
        return True

    def _crosscheck_plan(
        self,
        goal: str,
        plan: Plan,
        mode: ExecutionMode,
        *,
        start: int = 0,
    ) -> dict[int, CrossCheckResult]:
        """Ask the optional second model to verify each non-hard-blocked step.

        Called outside the control-plane lock. Never bypasses a hard block: any
        step already classified as prohibited is left to the deterministic
        policy. A verifier exception fails closed (treated as a divergence).
        """

        provider = self.crosscheck
        if provider is None:
            return {}
        results: dict[int, CrossCheckResult] = {}
        for index, item in enumerate(plan.steps, start=start):
            action = item.action.normalized()
            try:
                base = self.policy.evaluate(action, mode)
            except AppError:
                continue
            if base.prohibited:
                continue
            coords = None
            if action.type == ActionType.CLICK_AT and action.x is not None and action.y is not None:
                coords = (float(action.x), float(action.y))
            try:
                result = provider.verify(
                    intent=goal,
                    coords=coords,
                    risk=base.risk.value,
                    primary={
                        "decision": base.decision.value,
                        "rule_id": base.rule_id,
                        "risk": base.risk.value,
                        "action": action.to_dict(),
                    },
                )
            except Exception:  # noqa: BLE001 - verifier failure must fail closed
                result = CrossCheckResult(agree=False, reason="第二模型核验异常，已降级为逐次审批。")
            if not result.agree:
                results[index] = result
        return results

    def _evaluate(self, task, session, action, mode):
        decision = self.policy.evaluate(action, mode, target=session.driver.target_context(action))
        if decision.prohibited:
            return decision
        if getattr(session.driver, "capsule_input", False):
            if task.get("capsule_vision"):
                switch = action.type == ActionType.OPEN_APP and action.app in task.get("vision_apps", ())
                if not switch and action.type not in (ActionType.CLICK_ELEMENT, ActionType.TYPE_TEXT, ActionType.CLICK_AT):
                    raise AppError("INVALID_VISUAL_PLAN", "视觉任务不允许该操作。", status=403)
                return PolicyDecision(PolicyAction.REQUIRE_APPROVAL, decision.risk, "approval.capsule_vision",
                                      ("模型建议仅针对本次画面。请核实目标、内容与后果。", *decision.reasons))
            if action.type not in (ActionType.OPEN_APP, ActionType.TYPE_TEXT, ActionType.CLICK_ELEMENT) and mode == ExecutionMode.ACT:
                raise AppError("CAPSULE_LOCAL_ONLY", "真实胶囊不支持此动作。", status=403)
            launch = action.type == ActionType.OPEN_APP
            return PolicyDecision(PolicyAction.REQUIRE_APPROVAL, decision.risk,
                                  "approval.capsule_launch" if launch else "approval.capsule_input",
                                  ("即将操作真实 Windows 桌面，请核对应用和内容。", *decision.reasons))
        if not task.get("remote_desktop"):
            aliases = getattr(session.driver, "registered", {})
            if any(s["action"].get("app") in aliases for s in task["plan"]) or action.app in aliases:
                return PolicyDecision(PolicyAction.REQUIRE_APPROVAL, decision.risk, "approval.registered_app",
                                      ("自定义应用操作，请核对应用、目标和内容。", *decision.reasons))
            return decision
        if action.type not in (ActionType.OPEN_APP, ActionType.TYPE_TEXT, ActionType.CLICK_ELEMENT):
            raise AppError("CAPABILITY_NOT_GRANTED", "手机动作超出已授权范围。", status=403)
        return PolicyDecision(PolicyAction.REQUIRE_APPROVAL, decision.risk, "approval.mobile_desktop",
                              ("手机请求操作真实 Windows 桌面。请核对目标与完整内容，批准仅本步有效。",))

    def _offer_recovery(self, task: dict, session: _TaskSession) -> None:
        cp = task.get("checkpoint")
        if (task["status"] not in TERMINAL_STATUSES and not session.stop_event.is_set()
                and not task.get("remote_desktop") and not task.get("capsule_vision") and session.driver is self.driver
                and task["recovery_count"] < MAX_RECOVERIES and cp and cp["verified"]
                and cp["next_step"] == task["current_step"] < MAX_TASK_STEPS
                and not any(step.get("approval") for step in task["plan"])):
            task["can_recover"] = True
            self._recovery_id = task["id"]

    def _execute(self, task_id: str, session: _TaskSession, provider: ModelProvider) -> None:
        self._checkpoint(task_id, session)
        with self._lock:
            task = self.repo.get_task(task_id)
            if task is None or task["status"] in {s.value for s in TERMINAL_STATUSES}:
                raise _Stopped
            if task["status"] not in (TaskStatus.RUNNING.value, TaskStatus.PAUSED.value):
                task["status"] = TaskStatus.RUNNING.value
                self._persist_locked(task)
                self.repo.append_event(
                    task_id,
                    "task.started",
                    {"step_count": task["total_steps"], "mode": task["mode"]},
                )

        while True:
            self._checkpoint(task_id, session)
            with self._lock:
                task = self.repo.get_task(task_id)
                if task is None or task["status"] in {s.value for s in TERMINAL_STATUSES}:
                    raise _Stopped
                if task["status"] == TaskStatus.PAUSED.value:
                    continue
                plan = task.get("plan", [])
                index = int(task.get("current_step", 0))
                if index >= len(plan):
                    self._complete_success_locked(task)
                    return
                step = plan[index]
                try:
                    action = Action.from_dict(step["action"])
                except AppError as exc:
                    self._fail_task_locked(task, "ACTION_INTEGRITY_ERROR", "计划中的动作无法通过重新校验。", step_seq=index)
                    return
                mode = ExecutionMode(task["mode"])
                decision = self._evaluate(task, session, action, mode)
                marker = step.get("crosscheck")
                if isinstance(marker, dict) and marker.get("diverged") and not decision.prohibited:
                    # 规划期第二模型分歧：执行前再次降级为逐次审批（硬性禁止不可绕过）。
                    decision = PolicyDecision(
                        PolicyAction.REQUIRE_APPROVAL,
                        decision.risk,
                        "approval.crosscheck_divergence",
                        (
                            f"第二模型核验分歧（{CROSSCHECK_DIVERGENCE}）："
                            f"{marker.get('reason') or '主模型结论未通过第二模型核验。'}",
                            *decision.reasons,
                        ),
                    )
                expected_hash = self._approval_hash(task, index, action)
                step["risk"] = decision.risk.value
                step["decision"] = decision.decision.value
                step["rule_id"] = decision.rule_id
                step["reasons"] = list(decision.reasons)

                if decision.prohibited:
                    self.repo.append_event(
                        task_id,
                        "policy.blocked",
                        {
                            "step_seq": index,
                            "title": step["title"],
                            "action_summary": step["action_summary"],
                            "risk": decision.risk.value,
                            "rule_id": decision.rule_id,
                            "reasons": list(decision.reasons),
                        },
                    )
                    self._fail_task_locked(
                        task,
                        "POLICY_PROHIBITED",
                        f"第 {index + 1} 步「{step['title']}」命中硬性禁止策略：{decision.reasons[0]}",
                        step_seq=index,
                    )
                    return

                approved_once = step.get("state") == StepState.APPROVED_ONCE.value
                if approved_once:
                    approval = step.get("approval") or {}
                    # The execution lock is released during approval. A queued
                    # worker must not apply another task's draft or UIA snapshot.
                    if session.driver is self.driver and self._last_shared_task != task_id:
                        self._fail_task_locked(task, "APPROVAL_CONTEXT_CHANGED",
                                               "等待审批期间其他任务已使用该桌面，请重新发起任务。", step_seq=index)
                        return
                    if parse_iso(approval["expires_at"]) <= utc_now():
                        self._fail_task_locked(task, "APPROVAL_EXPIRED", "执行前审批已过期。", step_seq=index)
                        return
                    if approval.get("action_hash") != expected_hash:
                        self._fail_task_locked(
                            task,
                            "ACTION_HASH_MISMATCH",
                            "审批后动作哈希不一致，已拒绝执行。",
                            step_seq=index,
                        )
                        return
                    if decision.requires_approval:
                        step["state"] = StepState.RUNNING.value
                        step["approval"] = {**approval, "consumed": True, "consumed_at": isoformat()}
                    else:
                        step["state"] = StepState.PENDING.value
                        step["approval"] = None

                if decision.requires_approval and not approved_once:
                    if session.driver is self.driver:
                        self._last_shared_task = task_id
                    self._request_approval_locked(task, step, action, expected_hash, decision)
                    return

                approval_used = bool(approved_once and decision.requires_approval)
                step["state"] = StepState.RUNNING.value
                self._persist_locked(task)
                self.repo.append_event(
                    task_id,
                    "action.started",
                    {
                        "step_seq": index,
                        "title": step["title"],
                        "action_summary": step["action_summary"],
                        "risk": decision.risk.value,
                        "decision": decision.decision.value,
                        "rule_id": decision.rule_id,
                    },
                )

            pre_error: ActionResult | None = None
            effect = step.get("expected_effect") if task.get("vision_apps") else None
            baseline = None
            if action.type == ActionType.CLICK_AT or task.get("capsule_vision"):
                # 批准后、执行前重新抓取授权窗口画面：哈希不一致则审批失效、零输入（ADR 0018）。
                pre_error = self._verify_approval_frame(step)
                if not pre_error and effect:
                    baseline = session.driver.visual_baseline(fresh=True)
                    if not effect_possible(effect, baseline):
                        pre_error = ActionResult(False, False, "控件初态已变化，未点击。", "VISION_EFFECT_INVALID")
                if not pre_error and parse_iso(approval["expires_at"]) <= utc_now():
                    pre_error = ActionResult(False, False, "复核画面时审批已过期。", "APPROVAL_EXPIRED")
                if (task.get("vision_apps") and pre_error
                        and pre_error.error_code in ("FRAME_CHANGED", "VISION_EFFECT_INVALID")
                        and parse_iso(approval["expires_at"]) > utc_now()
                        and self._retry_vision(task_id, session, pre_error.error_code)):
                    if not self._plan(task_id, session, provider, retry_window=step["target_frame"]["window"]):
                        return
                    continue
            if pre_error is not None:
                result = pre_error
            else:
                if session.driver is self.driver:
                    self._last_shared_task = task_id
                result = session.driver.execute(action, session.stop_event)

            # This is outside _lock: UIA can take seconds. A successful dispatch
            # and a failed postcondition are different facts in the audit trail.
            frame = None
            post_error = None
            if result.executed and not session.stop_event.is_set():
                try:
                    frame = session.driver.observe_after(action, task["goal"], session.stop_event)
                    checkpoints.verify_observed_target(frame, action, task["segment_app"])
                    if action.type == ActionType.OPEN_APP and frame.driver_id == "windows-input":
                        result = ActionResult(True, True, "已复核目标进程、前台窗口和 UIA 窗口身份。")
                    elif baseline is not None:
                        # A delayed UI update may need a second read. No input
                        # or model call is repeated during this local check.
                        if not verify_effect(effect, baseline, frame) and not session.stop_event.wait(0.25):
                            frame = session.driver.observe_after(action, task["goal"], session.stop_event)
                            checkpoints.verify_observed_target(frame, action, task["segment_app"])
                        if not verify_effect(effect, baseline, frame):
                            raise AppError("VISION_EFFECT_UNCONFIRMED", "未观察到预期控件变化，请核对界面，未重试点击。")
                        change = "出现" if effect["kind"] == "appears" else "消失"
                        result = ActionResult(True, True, f"已观察到控件「{effect['name']}」{change}，仅确认界面变化。")
                except AppError as exc:
                    post_error = exc
                except Exception:
                    post_error = AppError("OBSERVATION_FAILED", "动作后无法确认目标状态。")
            elif result.executed:
                post_error = AppError("STOPPED", "停止后不再复核该动作。")

            # Preserve the driver's dispatch contract. The audit combines
            # dispatch and observation without inventing a driver failure.
            error_code = post_error.code if post_error else result.error_code
            verified = result.verified and post_error is None
            summary = f"动作已送达，后续复核失败：{post_error.message}" if post_error else result.summary

            with self._lock:
                task = self.repo.get_task(task_id)
                if task is None:
                    raise _Stopped
                plan = task.get("plan", [])
                step = plan[index]
                semantic = session.driver.capabilities().verification == "semantic"
                step["executed_at"] = isoformat()
                step["verification"] = (
                    VerificationStatus.VERIFIED.value if verified else VerificationStatus.UNVERIFIED.value
                )
                if result.executed:
                    step["state"] = StepState.DONE.value
                    step["result_summary"] = summary
                    step["error_code"] = error_code
                    task["current_step"] = index + 1
                    self.repo.append_event(
                        task_id, "observation.failed" if post_error or frame is None else "observation.checked",
                        {"step_seq": index, "error_code": error_code,
                         "element_count": len(frame.elements) if frame else 0,
                         "injection_flags": scan_untrusted_text(frame.untrusted_content) if frame else []},
                    )
                else:
                    step["state"] = StepState.FAILED.value
                    step["error_code"] = result.error_code or "ACTION_NOT_EXECUTED"
                    step["result_summary"] = result.summary
                self.repo.append_event(
                    task_id,
                    "action.completed",
                    {
                        "step_seq": index,
                        "executed": result.executed,
                        "verified": verified,
                        "summary": summary,
                        "error_code": error_code,
                        "approval_used": approval_used,
                    },
                )
                if task["status"] == TaskStatus.STOPPED.value:
                    # Stop won the race. Preserve the stop status; only record
                    # what already happened so the audit trail stays accurate.
                    if (task.pop("input_stopping", False) and not result.executed and error_code == "STOPPED"
                            and self._revision_source == task_id
                            and (not index or (task.get("checkpoint") or {}).get("verified"))):
                        task["can_revise"] = True
                        task["revision_review_required"] = True
                        task["result_summary"] = result.summary
                    self._persist_locked(task)
                    return
                if not result.executed:
                    if (result.error_code == "OBSERVATION_TIMEOUT" and session.driver.capabilities().id == "windows-input"
                            and action.type in (ActionType.CLICK_ELEMENT, ActionType.TYPE_TEXT)):
                        self._offer_recovery(task, session)
                    outcome = "未执行" if result.error_code == "OBSERVATION_TIMEOUT" else "未完成"
                    self._fail_task_locked(
                        task,
                        result.error_code or "ACTION_NOT_EXECUTED",
                        f"第 {index + 1} 步{outcome}：{result.summary}",
                        step_seq=index,
                    )
                    return
                if post_error or frame is None:
                    self._fail_task_locked(task, error_code or "OBSERVATION_FAILED", summary)
                    return
                if semantic and not result.verified:
                    self._fail_task_locked(
                        task,
                        "STEP_VERIFICATION_FAILED",
                        f"第 {index + 1} 步执行后未通过状态校验，任务已安全失败。",
                        step_seq=index,
                    )
                    return
                task["segment_app"] = frame.app
                task["checkpoint"] = checkpoints.capture(task, frame)
                self._persist_locked(task)
                self.repo.append_event(task_id, "checkpoint.saved", task["checkpoint"])
                more = index + 1 < len(plan)
                replan = (action.type == ActionType.OPEN_APP and more) or (not more and task["replan"])
                if replan and not task["checkpoint"]["verified"]:
                    self._fail_task_locked(task, "REPLAN_UNVERIFIED", "已执行步骤尚未验证，拒绝自动重规划。")
                    return
                if replan and task["current_step"] >= MAX_TASK_STEPS:
                    self._fail_task_locked(task, "STEP_BUDGET_EXCEEDED", "任务已达到总步数上限。")
                    return

            if session.stop_event.is_set():
                raise _Stopped
            if replan and not self._plan(task_id, session, provider, frame):
                return

    def _verify_approval_frame(self, step: dict[str, Any]) -> ActionResult | None:
        """Re-capture the authorized window and require the approved frame unchanged.

        Returns ``None`` when the fresh in-memory frame matches the bound hash
        (execution may proceed); otherwise returns an unexecuted ActionResult
        with a stable error code so zero input is sent.
        """

        binding = step.get("target_frame")
        vision = self.vision
        if (
            not isinstance(binding, dict)
            or not isinstance(binding.get("sha256"), str)
            or vision is None
            or getattr(vision, "vision", False) is not True
        ):
            return ActionResult(
                False, False, "缺少可复核的授权画面，已拒绝执行。", "VISION_REQUIRED"
            )
        try:
            if getattr(self.driver, "capsule_input", False):
                self.driver.authorize_window(binding.get("window") or {})
            result = vision.capture(ocr=False, preview=True, expected=binding.get("window"))
        except AppError as exc:
            return ActionResult(False, False, f"无法重新截取目标窗口以复核画面：{exc.message}", exc.code)
        frame, reason = build_vision_frame(result, app=str((binding.get("window") or {}).get("process") or ""))
        if frame is None:
            return ActionResult(False, False, f"重新截取的画面不可用（{reason}），已拒绝执行。", "VISION_FRAME_UNAVAILABLE")
        if frame.sha256 != binding.get("sha256"):
            return ActionResult(
                False,
                False,
                "当前窗口画面与批准时的截图不一致，操作已取消；请重新发起任务并在预览中核对目标。",
                "FRAME_CHANGED",
            )
        return None

    def _request_approval_locked(
        self,
        task: dict[str, Any],
        step: dict[str, Any],
        action: Action,
        expected_hash: str,
        decision: PolicyDecision,
    ) -> None:
        requested = utc_now()
        expires = requested + timedelta(seconds=self.approval_ttl_seconds)
        pending = {
            "step_seq": step["index"],
            **{key: step[key] for key in ("expected_effect", "replan") if key in step},
            "title": step["title"],
            "action": action.to_dict(),
            "action_summary": action.describe(),
            "action_hash": expected_hash,
            "risk": decision.risk.value,
            "rule_id": decision.rule_id,
            "reasons": list(decision.reasons),
            "requested_at": isoformat(requested),
            "expires_at": isoformat(expires),
        }
        step["state"] = StepState.WAITING_APPROVAL.value
        step["approval"] = {
            "action_hash": expected_hash,
            "requested_at": isoformat(requested),
            "expires_at": isoformat(expires),
            "consumed": False,
        }
        task["pending_approval"] = pending
        task["status"] = TaskStatus.WAITING_APPROVAL.value
        self._persist_locked(task)
        self.repo.append_event(
            task["id"],
            "approval.required",
            {
                "step_seq": step["index"],
                "title": step["title"],
                "action_summary": pending["action_summary"],
                "risk": pending["risk"],
                "rule_id": pending["rule_id"],
                "reasons": pending["reasons"],
                "action_hash": expected_hash,
                "expires_at": pending["expires_at"],
            },
        )

    def _complete_success_locked(self, task: dict[str, Any]) -> None:
        self._approval_frames.pop(task.get("id", ""), None)
        steps = task.get("plan", [])
        done_steps = [step for step in steps if step["state"] == StepState.DONE.value]
        # "semantic" drivers verify every action (an unverified step fails the
        # task); "value_pattern" drivers verify only the actions they can read
        # back, so a task counts as verified only when every done step is.
        verifiable = self.driver.capabilities().verification in {"semantic", "value_pattern"}
        all_verified = bool(done_steps) and all(
            step["verification"] == VerificationStatus.VERIFIED.value for step in done_steps
        )
        if verifiable and all_verified:
            task["verification"] = VerificationStatus.VERIFIED.value
            task["result_summary"] = f"已完成并验证 {len(done_steps)} 个动作。"
            if task.get("vision_apps"):
                task["result_summary"] = f"已核对 {len(done_steps)} 步界面结果，请确认最终目标是否达成。"
        else:
            task["verification"] = VerificationStatus.UNVERIFIED.value
            task["result_summary"] = (
                f"已执行 {len(done_steps)} 个动作。"
                + " 注意：存在未经状态验证的动作，不视为已验证完成。"
            )
        task["status"] = TaskStatus.COMPLETED.value
        task["error_code"] = None
        task["error_message"] = None
        self._persist_locked(task)
        self.repo.append_event(
            task["id"],
            "task.completed",
            {"verification": task["verification"], "result_summary": task["result_summary"]},
        )

import { useEffect, useRef, useState } from "react";
import { Check, CircleAlert, Clock3, ShieldAlert, X } from "lucide-react";
import type { ApprovalPreview, PendingApproval } from "../types";
import { api } from "../api";
import { formatClock, riskLabel } from "../format";
import { Badge } from "./Badge";
import { Button } from "./Button";

interface ApprovalCardProps {
  approval: PendingApproval;
  busy: boolean;
  error: string | null;
  onResolve: (decision: "approve_once" | "reject") => void;
  taskId?: string;
  compact?: boolean;
  cancelCountdown?: number;
}

function hasTargetRect(rect: ApprovalPreview["target_rect"]) {
  return !!rect && [rect.x, rect.y, rect.width, rect.height].every(Number.isFinite) &&
    rect.x >= 0 && rect.y >= 0 && rect.width > 0 && rect.height > 0 &&
    rect.x + rect.width <= 1 + Number.EPSILON && rect.y + rect.height <= 1 + Number.EPSILON;
}

export function ApprovalCard({ approval, busy, error, onResolve, taskId, compact = false, cancelCountdown }: ApprovalCardProps) {
  const [now, setNow] = useState(() => Date.now());
  const visual = approval.rule_id === "approval.capsule_vision";
  const remote = visual || ["approval.mobile_desktop", "approval.registered_app", "approval.capsule_input"].includes(approval.rule_id)
    || (approval.rule_id === "approval.capsule_launch" && approval.step_seq > 0);
  const clickAt = approval.action.type === "click_at";
  const switchApp = visual && approval.action.type === "open_app";
  const effect = approval.expected_effect;
  const needsPreview = visual || clickAt;
  const [preview, setPreview] = useState<ApprovalPreview | null>(null);
  const [previewState, setPreviewState] = useState<"idle" | "loading" | "ready" | "unavailable">("idle");
  const [waiting, setWaiting] = useState(false);
  const pending = useRef<number | undefined>(undefined);

  useEffect(() => {
    if (!needsPreview || !taskId) {
      setPreview(null);
      setPreviewState(needsPreview ? "unavailable" : "idle");
      return;
    }
    let cancelled = false;
    setPreview(null);
    setPreviewState("loading");
    api.approvalPreview(taskId)
      .then((data) => {
        if (cancelled) return;
        if (data.task_id !== taskId || data.action_hash !== approval.action_hash || data.step_seq !== approval.step_seq ||
            data.mime !== "image/jpeg" || !data.jpeg ||
            (visual && !clickAt && !switchApp && !hasTargetRect(data.target_rect)) ||
            (clickAt && (data.x !== approval.action.x || data.y !== approval.action.y))) {
          setPreviewState("unavailable");
          return;
        }
        setPreview(data);
      })
      .catch(() => {
        if (!cancelled) setPreviewState("unavailable");
      });
    return () => { cancelled = true; };
  }, [needsPreview, visual, switchApp, clickAt, taskId, approval.action_hash, approval.step_seq, approval.action.x, approval.action.y]);
  const blocked = needsPreview && (previewState !== "ready" || !preview ||
    preview.task_id !== taskId || preview.action_hash !== approval.action_hash || preview.step_seq !== approval.step_seq);
  useEffect(() => {
    const cancel = () => {
      window.clearTimeout(pending.current);
      setWaiting(false);
    };
    const onVisibility = () => { if (document.hidden && compact) cancel(); };
    // A local stop/hide must cancel even before the server acknowledges it.
    cancel();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearTimeout(pending.current);
    };
  }, [approval.action_hash, busy, blocked, compact, cancelCountdown]);
  function approve() {
    if (!remote) return onResolve("approve_once");
    if (waiting) {
      window.clearTimeout(pending.current);
      setWaiting(false);
      return;
    }
    setWaiting(true);
    pending.current = window.setTimeout(() => {
      setWaiting(false);
      if (Date.now() < expiresAt && (!compact || !document.hidden)) {
        if (approval.rule_id.startsWith("approval.capsule_")) window.handrailWindow?.yieldFocus();
        onResolve("approve_once");
      }
    }, 3000);
  }

  useEffect(() => {
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [approval.action_hash]);

  const expiresAt = new Date(approval.expires_at).getTime();
  const remaining = Number.isFinite(expiresAt) ? Math.max(0, Math.ceil((expiresAt - now) / 1000)) : 0;
  const expired = remaining <= 0;

  return (
    <section
      role="group"
      aria-labelledby="approval-title"
      data-testid="approval-card"
      className={compact ? "border-t border-signal-500/35 bg-signal-50" :
        "overflow-hidden rounded-[1.75rem] border border-signal-500/35 bg-signal-50 shadow-lift"}
    >
      <div className={compact ? "px-4 pt-3" : "border-b border-signal-500/20 bg-gradient-to-r from-signal-100/90 to-signal-50 px-5 py-4 sm:px-7"}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className="flex size-9 items-center justify-center rounded-xl bg-signal-500 text-white shadow-sm">
              <ShieldAlert className="size-4.5" aria-hidden="true" />
            </span>
            <div>
              {!compact && <div className="text-[11px] font-bold uppercase tracking-[0.18em] text-signal-700">
                Human approval required
              </div>}
              <h2 id="approval-title" className="text-base font-bold text-ink-950">
                这个动作需要你亲自决定
              </h2>
            </div>
          </div>
          <Badge tone={expired ? "red" : "amber"} dot>
            <Clock3 className="size-3" aria-hidden="true" />
            {expired ? "审批已过期" : `剩余 ${formatClock(remaining)}`}
          </Badge>
        </div>
      </div>

      <div className={compact ? "space-y-2.5 px-4 pt-2.5 pb-4" : "space-y-4 px-5 py-5 sm:px-7 sm:py-6"}>
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone="amber">步骤 #{approval.step_seq + 1}</Badge>
          <Badge tone="amber">{riskLabel(approval.risk)}</Badge>
          <span className="text-sm font-bold text-ink-950">{approval.title}</span>
        </div>

        <div className="rounded-2xl border border-signal-500/20 bg-white/80 px-4 py-3">
          <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-signal-700">
            待执行动作
          </div>
          <p className="mt-1.5 break-words font-mono text-sm font-semibold leading-6 text-ink-950">
            {approval.action_summary}
          </p>
          {approval.action.text && <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-all text-sm">{approval.action.text}</pre>}
        </div>

        {needsPreview ? (
          <div>
            <div className="text-xs font-bold text-ink-800">{switchApp ? "切换前的当前窗口" :
              clickAt ? "点击前预览（蓝点为将点击的位置）" :
              preview?.target_rect ? "蓝框标出本次操作的控件" : "本次规划所用的窗口截图"}</div>
            {preview ? (
              <div className="relative mt-1.5 overflow-hidden rounded-xl border border-signal-500/20 bg-ink-950">
                <img
                  src={`data:${preview.mime};base64,${preview.jpeg}`}
                  alt={switchApp ? "切换前的窗口预览" : clickAt ? "坐标点击目标预览" : "视觉操作窗口预览"}
                  onLoad={() => setPreviewState("ready")}
                  onError={() => { setPreview(null); setPreviewState("unavailable"); }}
                  className="block w-full"
                />
                {!clickAt && preview.target_rect && <span aria-hidden="true" data-testid="approval-target-rect"
                  className="pointer-events-none absolute rounded-sm border-2 border-blue-600 ring-1 ring-white"
                  style={{ left: preview.target_rect.x * 100 + "%", top: preview.target_rect.y * 100 + "%",
                    width: preview.target_rect.width * 100 + "%", height: preview.target_rect.height * 100 + "%" }} />}
                {clickAt && preview.x != null && preview.y != null && <span
                  aria-hidden="true"
                  data-testid="approval-target-dot"
                  className="pointer-events-none absolute size-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-blue-500 shadow"
                  style={{ left: `${preview.x * 100}%`, top: `${preview.y * 100}%` }}
                />}
              </div>
            ) : (
              <p role="status" className="mt-1.5 text-xs leading-5 text-ink-600">
                {previewState === "unavailable"
                  ? visual ? "预览不可用或目标位置无效。请拒绝并核对目标后重新发起。"
                    : "预览不可用（画面已变化、审批已失效或未启用 --vision）。请拒绝并在核对目标后重新发起。"
                  : "正在加载窗口预览…"}
              </p>
            )}
            {switchApp ? <p className="mt-1.5 break-words text-xs font-semibold text-ink-700">
              批准后将打开或切换到 {approval.action.app}，并核对前台窗口。
            </p> : clickAt ? <p className="mt-1.5 break-all font-mono text-xs text-ink-700">
              目标：{approval.action.label || "未命名"} · x={Number(approval.action.x ?? 0).toFixed(3)} · y={Number(approval.action.y ?? 0).toFixed(3)}（相对授权窗口客户区）
            </p> : <p className="mt-1.5 break-all text-xs text-ink-700">
              {approval.action.type === "type_text" ? "输入到" : "点击"} · {approval.action.label || "控件"}（{approval.action.element_id}）
            </p>}
            {visual && effect && <p className="mt-1.5 break-words text-xs font-semibold text-ink-700">
              预期变化 · 「<bdi>{effect.name}</bdi>」({effect.role}) {effect.kind === "appears" ? "出现" : "消失"}
            </p>}
            <p className="mt-1 text-xs leading-5 text-ink-500">
              执行前会重新抓帧比对，画面变化即取消操作。
              {!switchApp && approval.action.type !== "type_text" &&
                (effect ? "控件变化不能证明业务成功。" : "点击后不验证业务效果。")}
            </p>
            {visual && approval.replan && <p className="mt-1 text-xs font-semibold text-signal-700">
              验证通过后会继续发送窗口截图，下一步仍需批准。
            </p>}
          </div>
        ) : null}

        <div>
          <div className="text-xs font-bold text-ink-800">为什么需要审批</div>
          <ul className="mt-1.5 space-y-1.5">
            {approval.reasons.map((reason) => (
              <li key={reason} className="flex items-start gap-2 text-sm leading-6 text-ink-700">
                <span className="mt-2.5 size-1.5 shrink-0 rounded-full bg-signal-500" aria-hidden="true" />
                {reason}
              </li>
            ))}
          </ul>
        </div>

        <details open={!compact} className="rounded-xl border border-signal-500/15 bg-signal-50/60 px-3.5 py-2.5">
          <summary className="cursor-pointer text-[10px] font-bold uppercase tracking-[0.16em] text-signal-700">
            绑定动作哈希 · 一次性
          </summary>
          <code className="mt-1 block break-all text-[11px] leading-5 text-ink-700">
            {approval.action_hash}
          </code>
        </details>

        <p className="text-xs leading-5 text-ink-500">
          批准只对当前步骤的精确动作生效，且仅可使用一次；动作变化、审批过期或任务停止后立即失效。
          桌面策略引擎会在执行前再次校验授权与目标。
        </p>

        {error ? (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-danger-500/25 bg-danger-50 px-3.5 py-2.5 text-sm leading-6 text-danger-700"
          >
            <CircleAlert className="mt-1 size-4 shrink-0" aria-hidden="true" />
            <span>{error}</span>
          </div>
        ) : null}

        {remote && <p role="status" className="text-sm font-semibold text-signal-700">
          {switchApp ? waiting ? "请立即切回图中窗口，等待系统切换应用。" : "批准后请在 3 秒内切回图中窗口，由系统切换应用。"
            : waiting ? "请立即切回审批前的目标窗口，保持前台。" : "即将操作真实桌面。点击批准后有 3 秒切回原前台窗口，目标不符会停止。"}
        </p>}
        <div className={compact ? "flex flex-wrap justify-end gap-2" : "flex flex-col-reverse gap-2.5 sm:flex-row sm:items-center sm:justify-end"}>
          <Button variant="secondary" disabled={busy || expired || waiting} onClick={() => onResolve("reject")}>
            <X className="size-4" aria-hidden="true" />
            拒绝并终止
          </Button>
          <Button variant="amber" disabled={busy || blocked || expired || (remote && !waiting && remaining <= 3)} onClick={approve}>
            <Check className="size-4" aria-hidden="true" />
            {waiting ? "取消倒计时" : remote ? "3 秒后批准这一次" : "批准这一次"}
          </Button>
        </div>
      </div>
    </section>
  );
}

import { useEffect, useRef } from "react";
import { stepStateLabel, verificationLabel } from "../format";
import type { Task } from "../types";

export function CapsuleProgress({ task, request }: { task: Task; request: number }) {
  const details = useRef<HTMLDetailsElement>(null);
  const last = useRef(request);
  useEffect(() => {
    if (last.current !== request && details.current) {
      details.current.open = true;
      details.current.scrollIntoView?.({ block: "nearest" });
    }
    last.current = request;
  }, [request]);
  const prior = task.revision?.verified_steps.length ?? 0;
  const done = task.plan.filter(s => s.state === "done" && s.verification === "verified").length;
  const running = task.plan.find(s => s.state === "running");
  if (task.mode !== "act" || (!task.plan.length && !prior)) return null;

  return (
    <details ref={details} className="mt-2 rounded-xl bg-ink-100/70 px-3 py-1.5 text-xs leading-5">
      <summary className="focus-ring cursor-pointer font-semibold text-ink-700">
        操作记录 · 已验证 {prior + done} 步
        {running && task.status === "running" && <span className="ml-2 text-rail-700">正在{running.title}</span>}
      </summary>
      <ol aria-label="本次操作记录" className="mt-1 max-h-36 space-y-1.5 overflow-auto">
        {prior > 0 && <li>改口前已验证 {prior} 步，原审批已失效。</li>}
        {task.plan.map(step => {
          const stopped = task.status === "stopped" && ["pending", "running"].includes(step.state);
          const label = step.state === "done" ? verificationLabel(step.verification)
            : stopped ? (step.state === "pending" ? "未执行" : "正在停止") : stepStateLabel(step.state);
          return <li className="border-t border-ink-950/10 pt-1" key={step.index}>
            <div className="flex items-baseline justify-between gap-3">
              <span className="min-w-0 break-words font-medium">{step.index + 1}. {step.title}</span>
              <span className="shrink-0 text-ink-700">{label}</span>
            </div>
            {step.result_summary && <p className="break-words text-ink-700">{step.result_summary}</p>}
          </li>;
        })}
      </ol>
    </details>
  );
}

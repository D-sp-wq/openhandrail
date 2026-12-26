import type { ReactNode } from "react";
import type { TaskStatus, VerificationStatus } from "../types";
import type { Tone } from "../format";
import { statusDetail, statusTone } from "../format";

const toneClasses: Record<Tone, string> = {
  neutral: "border-ink-950/12 bg-white/75 text-ink-700",
  green: "border-rail-500/20 bg-rail-50 text-rail-700",
  amber: "border-signal-500/25 bg-signal-50 text-signal-700",
  red: "border-danger-500/25 bg-danger-50 text-danger-700",
  blue: "border-sky-600/20 bg-sky-50 text-sky-700",
  violet: "border-violet-600/20 bg-violet-50 text-violet-700",
  slate: "border-ink-950/10 bg-paper-200/70 text-ink-700",
  dark: "border-ink-900 bg-ink-950 text-paper-50",
};

interface BadgeProps {
  tone?: Tone;
  children: ReactNode;
  dot?: boolean;
  className?: string;
  title?: string;
}

export function Badge({ tone = "neutral", children, dot = false, className = "", title }: BadgeProps) {
  const dotClasses: Record<Tone, string> = {
    neutral: "bg-ink-500",
    green: "bg-rail-500",
    amber: "bg-signal-500",
    red: "bg-danger-500",
    blue: "bg-sky-600",
    violet: "bg-violet-600",
    slate: "bg-ink-300",
    dark: "bg-rail-200",
  };
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold leading-none whitespace-nowrap ${toneClasses[tone]} ${className}`}
    >
      {dot ? <span className={`size-1.5 rounded-full ${dotClasses[tone]}`} aria-hidden="true" /> : null}
      {children}
    </span>
  );
}

interface StatusPillProps {
  status: TaskStatus;
  verification: VerificationStatus;
  live?: boolean;
}

export function StatusPill({ status, verification, live = false }: StatusPillProps) {
  return (
    <Badge tone={statusTone(status)} dot className={live ? "animate-pulse-soft" : ""}>
      {statusDetail(status, verification)}
    </Badge>
  );
}

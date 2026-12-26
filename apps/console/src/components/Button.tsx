import type { ButtonHTMLAttributes } from "react";

type Variant = "primary" | "amber" | "secondary" | "ghost" | "danger" | "dangerSolid" | "sidebar" | "sidebarAmber";
type Size = "sm" | "md" | "lg";

const base =
  "focus-ring inline-flex shrink-0 items-center justify-center gap-2 rounded-xl border font-semibold transition duration-200 disabled:cursor-not-allowed disabled:opacity-45 motion-safe:active:translate-y-px";

const variants: Record<Variant, string> = {
  primary:
    "border-ink-950 bg-ink-950 text-paper-50 shadow-sm hover:border-ink-800 hover:bg-ink-800",
  amber:
    "border-signal-600 bg-signal-500 text-white shadow-sm hover:border-signal-700 hover:bg-signal-600",
  secondary:
    "border-ink-950/15 bg-white text-ink-950 hover:border-ink-950/30 hover:bg-paper-50",
  ghost: "border-transparent bg-transparent text-ink-700 hover:bg-ink-950/5 hover:text-ink-950",
  danger:
    "border-danger-500/30 bg-danger-50 text-danger-700 hover:border-danger-500/60 hover:bg-danger-100",
  dangerSolid:
    "border-danger-600 bg-danger-500 text-white shadow-sm hover:border-danger-700 hover:bg-danger-600",
  sidebar: "border-white/15 bg-white/8 text-paper-50 hover:border-white/25 hover:bg-white/14",
  sidebarAmber:
    "border-signal-200/60 bg-signal-100 text-ink-950 shadow-sm hover:border-white hover:bg-white",
};

const sizes: Record<Size, string> = {
  sm: "h-9 rounded-lg px-3 text-sm",
  md: "h-11 px-4 text-sm",
  lg: "h-12 px-5 text-[15px]",
};

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
}

export function Button({ variant = "primary", size = "md", className = "", type = "button", ...props }: ButtonProps) {
  return (
    <button
      type={type}
      className={`${base} ${variants[variant]} ${sizes[size]} ${className}`}
      {...props}
    />
  );
}

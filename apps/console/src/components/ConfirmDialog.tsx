import { useEffect } from "react";
import { CircleAlert, Trash2, X } from "lucide-react";
import { Button } from "./Button";

interface ConfirmDialogProps {
  title: string;
  description: string;
  confirmLabel: string;
  busy: boolean;
  error: string | null;
  onConfirm: () => void;
  onClose: () => void;
}

export function ConfirmDialog({
  title,
  description,
  confirmLabel,
  busy,
  error,
  onConfirm,
  onClose,
}: ConfirmDialogProps) {
  useEffect(() => {
    document.getElementById("confirm-cancel")?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, onClose]);

  return (
    <div
      className="fixed inset-0 z-[60] flex items-end justify-center bg-ink-950/60 p-0 backdrop-blur-[3px] sm:items-center sm:p-5"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="confirm-title"
        aria-describedby="confirm-description"
        className="w-full max-w-md animate-rise rounded-t-[1.75rem] border border-white/25 bg-paper-50 p-6 shadow-lift sm:rounded-[1.75rem]"
      >
        <div className="flex items-start justify-between gap-4">
          <span className="flex size-11 shrink-0 items-center justify-center rounded-2xl bg-danger-50 text-danger-600">
            <Trash2 className="size-5" aria-hidden="true" />
          </span>
          <button
            type="button"
            aria-label="关闭确认框"
            onClick={onClose}
            disabled={busy}
            className="focus-ring inline-flex size-9 items-center justify-center rounded-xl text-ink-500 transition hover:bg-ink-950/5 hover:text-ink-950 disabled:opacity-45"
          >
            <X className="size-4.5" aria-hidden="true" />
          </button>
        </div>
        <h2 id="confirm-title" className="mt-4 text-xl font-black tracking-tight text-ink-950">
          {title}
        </h2>
        <p id="confirm-description" className="mt-2 text-sm leading-6 text-ink-600">
          {description}
        </p>
        {error ? (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2.5 rounded-xl border border-danger-500/25 bg-danger-50 px-3.5 py-3 text-sm leading-6 text-danger-700"
          >
            <CircleAlert className="mt-1 size-4 shrink-0" aria-hidden="true" />
            <span>{error}</span>
          </div>
        ) : null}
        <div className="mt-6 flex flex-col-reverse gap-2.5 sm:flex-row sm:justify-end">
          <Button id="confirm-cancel" variant="secondary" disabled={busy} onClick={onClose}>
            取消
          </Button>
          <Button variant="dangerSolid" disabled={busy} onClick={onConfirm}>
            <Trash2 className="size-4" aria-hidden="true" />
            {busy ? "正在清空…" : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}

import { useEffect, useRef, useState } from "react";
import { ScanText } from "lucide-react";
import { api } from "../api";
import { errorMessage } from "../format";
import type { SystemInfo } from "../types";
import { notepadDraft, type WindowFrame } from "../../../../packages/shared-contracts/mobile";
import { Button } from "./Button";

export function WindowCapture({ vision, canWrite, draft }: {
  vision: NonNullable<SystemInfo["vision"]>; canWrite: boolean; draft: (goal: string) => void;
}) {
  const [frame, show] = useState<WindowFrame>();
  const [ocr, recognize] = useState(true);
  const [error, report] = useState("");
  const [stage, setStage] = useState<"idle" | "waiting" | "reading">("idle");
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  function start() {
    show(undefined);
    report("");
    setStage("waiting");
    timer.current = window.setTimeout(async () => {
      setStage("reading");
      try { show(await api.capture(ocr)); }
      catch (err) { report(errorMessage(err)); }
      finally { setStage("idle"); }
    }, 3000);
  }
  const goal = notepadDraft(frame);
  return <section className="mt-5 rounded-2xl border border-rail-500/30 bg-rail-50 p-4 text-sm text-ink-800">
    <div className="flex flex-wrap items-center gap-3">
      <ScanText className="size-5 text-rail-700" aria-hidden="true" />
      <strong>前台窗口截图</strong>
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={ocr} disabled={stage !== "idle"} onChange={e => recognize(e.target.checked)} />
        本地文字识别
      </label>
      {stage === "waiting" ? <Button variant="secondary" size="sm" onClick={() => {
        clearTimeout(timer.current); setStage("idle");
      }}>取消截图</Button> : <Button variant="secondary" size="sm" disabled={stage !== "idle"} onClick={start}>
        {stage === "reading" ? "正在读取…" : "3 秒后截图"}
      </Button>}
    </div>
    <p className="mt-2 break-all text-xs leading-5" role="status">
      {stage === "waiting" ? "请切换到目标窗口，保持窗口在前台。" :
        "仅允许 " + vision.apps.join("、") + " · 遮罩 " + vision.mask_count + " 处 · 预览不会写入任务历史"}
    </p>
    {vision.ocr_context && <p className="mt-2 text-xs text-danger-700">已启用 OCR 上下文。使用外部模型规划时，将额外发送获准前台窗口的识别文字。</p>}
    {vision.vision_input && <p className="mt-2 text-xs text-danger-700">已启用视觉输入（--vision，ADR 0017）：授权窗口的内存截图会随规划发送给支持图像输入的模型，不落盘、失败降级为无图规划。</p>}
    {error && <p role="alert" className="mt-2 text-danger-700">{error}</p>}
    {frame && frame.status === "masked" && <p role="status" className="mt-3 text-xs leading-5">
      前台应用 {frame.app} 已按隐私遮罩丢弃截图预览与识别文字（遮罩决策已写入审计）。
    </p>}
    {frame && frame.status !== "masked" && <div className="mt-3 space-y-3">
      <img className="max-h-80 w-full rounded-xl bg-ink-950 object-contain" src={"data:image/jpeg;base64," + frame.jpeg}
        alt={frame.app + " 窗口预览"} />
      <p className="text-xs">{frame.app} · {frame.width} × {frame.height}</p>
      {frame.status === "ok" ? <pre className="max-h-40 select-text overflow-auto whitespace-pre-wrap break-all rounded-xl bg-white p-3">{frame.text}</pre>
        : frame.status !== "disabled" && <p>{frame.status === "empty" ? "未识别到文字。" : "OCR 不可用，请检查系统语言包。"}</p>}
      <div className="flex flex-wrap gap-2">
        {canWrite && goal && <Button size="sm" onClick={() => draft(goal)}>生成记事本任务草稿</Button>}
        <Button size="sm" variant="secondary" onClick={() => show(undefined)}>清除预览</Button>
      </div>
      {canWrite && goal && <p className="text-xs">提交草稿后，文字将进入任务历史。请先核对内容与模型选择。</p>}
    </div>}
  </section>;
}

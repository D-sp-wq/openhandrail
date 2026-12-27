import { useEffect, useState } from "react";
import { Bell, Play, Square } from "lucide-react";
import { api } from "../api";
import { errorMessage } from "../format";
import type { WatchInfo } from "../types";
import { Badge } from "./Badge";
import { Button } from "./Button";

/**
 * 事件驱动感知 watch（ADR 0016）：默认关闭，显式声明成功/失败词后启动；
 * 活动期 100ms 自适应截帧、空闲退避至 800ms，哈希去重+差分阈值，变化后才 OCR；
 * 命中只通知不执行，隐私遮罩全程生效、帧不落盘。非实时视频监控。
 */
export function WatchCard({ initial }: { initial?: WatchInfo }) {
  const [info, setInfo] = useState<WatchInfo | undefined>(initial);
  const [success, setSuccess] = useState("");
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => { setInfo(initial); }, [initial]);

  async function run(action: () => Promise<WatchInfo>, done: string) {
    setBusy(true);
    setError("");
    try {
      setInfo(await action());
      setNotice(done);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  if (!info) {
    return <p className="text-xs text-ink-500">watch 状态尚未加载。</p>;
  }

  const terms = (value: string) =>
    value.split(/[,，、\s]+/).map((item) => item.trim()).filter(Boolean);
  const canStart = info.source_available && !info.enabled &&
    (terms(success).length > 0 || terms(failure).length > 0);
  const last = info.last_result;

  return (
    <div className="space-y-3">
      <p className="text-xs leading-5">
        声明成功/失败词后显式启动：活动期 <strong>100ms 一帧</strong>自适应截帧，
        空闲退避至 800ms，哈希去重+差分阈值，画面变化后才 OCR；
        <strong>命中只通知、不执行任何动作</strong>，隐私遮罩全程生效、帧不落盘。
        这是事件驱动感知，不是实时视频监控。
      </p>
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Badge tone={info.enabled ? "green" : "neutral"}>
          {info.enabled ? "watch 运行中" : info.state === "finished" ? "watch 已结束" : "watch 未启动（默认关闭）"}
        </Badge>
        {!info.source_available ? (
          <span className="text-ink-500">
            需以 <code>handrail serve --capture-app NAME.EXE</code> 显式授权截图后才能启动。
          </span>
        ) : null}
      </div>
      {last ? (
        <p className="text-xs leading-5 text-ink-600">
          上次结果：{last.status}
          {last.term ? `（命中「${last.term}」）` : ""}，采样 {last.frames_sampled} 帧、
          OCR {last.ocr_reads} 次、遮罩跳过 {last.masked_skips} 帧，未执行任何动作。
        </p>
      ) : null}
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-xs font-semibold text-ink-700">
          成功词
          <input
            aria-label="成功词"
            value={success}
            onChange={(event) => setSuccess(event.target.value)}
            placeholder="例如 构建成功"
            className="mt-1 block h-9 w-36 rounded-lg border border-ink-950/15 bg-white px-2.5 text-sm focus:border-rail-500 focus:outline-none"
          />
        </label>
        <label className="text-xs font-semibold text-ink-700">
          失败词
          <input
            aria-label="失败词"
            value={failure}
            onChange={(event) => setFailure(event.target.value)}
            placeholder="例如 构建失败"
            className="mt-1 block h-9 w-36 rounded-lg border border-ink-950/15 bg-white px-2.5 text-sm focus:border-rail-500 focus:outline-none"
          />
        </label>
        {info.enabled ? (
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            onClick={() => void run(() => api.stopWatch(), "watch 已停止，未执行任何动作。")}
          >
            <Square className="size-4" aria-hidden="true" /> 停止 watch
          </Button>
        ) : (
          <Button
            size="sm"
            variant="secondary"
            disabled={busy || !canStart}
            onClick={() => void run(
              () => api.startWatch({
                success_terms: terms(success),
                failure_terms: terms(failure),
              }),
              "watch 已启动，命中只通知不执行。",
            )}
          >
            <Play className="size-4" aria-hidden="true" /> 启动 watch
          </Button>
        )}
      </div>
      {notice ? (
        <p className="flex items-center gap-1 text-xs text-ink-600">
          <Bell className="size-3.5" aria-hidden="true" /> {notice}
        </p>
      ) : null}
      {error ? <p className="text-xs text-danger-700">{error}</p> : null}
    </div>
  );
}

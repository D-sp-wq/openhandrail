import { useEffect, useState } from "react";
import { EyeOff, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { api } from "../api";
import { errorMessage } from "../format";
import type { MaskMode, PrivacyMaskInfo, PrivacyMaskRule } from "../types";
import { Badge } from "./Badge";
import { Button } from "./Button";

const MODE_LABELS: Record<MaskMode, string> = {
  deny: "完全遮罩（deny）",
  mask_all: "抹除名称/值（mask_all）",
  allow: "放行（allow）",
};

/**
 * 按应用隐私遮罩设置（ADR 0015）：规则存服务端本地配置，遮罩决策进审计。
 * 银行/密码管理器建议清单默认不生效，用户点「应用建议清单」确认后才写入。
 */
export function PrivacyMaskCard({ initial }: { initial?: PrivacyMaskInfo }) {
  const [info, setInfo] = useState<PrivacyMaskInfo | undefined>(initial);
  const [pattern, setPattern] = useState("");
  const [mode, setMode] = useState<MaskMode>("deny");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => { setInfo(initial); }, [initial]);

  async function apply(input: { rules?: PrivacyMaskRule[]; apply_suggestions?: boolean }, done: string) {
    setBusy(true);
    setError("");
    try {
      setInfo(await api.updatePrivacyMask(input));
      setNotice(done);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  if (!info) {
    return <p className="text-xs text-ink-500">隐私遮罩状态尚未加载。</p>;
  }

  const pendingSuggestions = info.suggestions.filter((item) => !item.applied);

  return (
    <div className="space-y-3">
      <p className="text-xs leading-5">
        按进程名模式遮罩观察与截图：<strong>deny</strong> 丢弃元素与截图预览，
        <strong>mask_all</strong> 抹除元素名称/值并丢弃预览，<strong>allow</strong> 放行（首个命中生效）。
        遮罩决策与配置变更写入本地审计。当前来源：<code>{info.source}</code>，共 {info.rule_count} 条规则。
      </p>

      {info.rules.length ? (
        <ul className="space-y-1.5" aria-label="已生效遮罩规则">
          {info.rules.map((rule) => (
            <li key={rule.pattern} className="flex items-center gap-2 text-xs">
              <code className="rounded bg-ink-950/5 px-1.5 py-0.5">{rule.pattern}</code>
              <Badge tone={rule.mode === "deny" ? "red" : rule.mode === "mask_all" ? "amber" : "green"}>
                {MODE_LABELS[rule.mode]}
              </Badge>
              <button
                type="button"
                aria-label={`删除规则 ${rule.pattern}`}
                disabled={busy}
                className="focus-ring ml-auto inline-flex size-7 items-center justify-center rounded-lg text-ink-500 transition hover:bg-danger-50 hover:text-danger-700"
                onClick={() => void apply(
                  { rules: info.rules.filter((item) => item.pattern !== rule.pattern) },
                  `已删除规则 ${rule.pattern}。`,
                )}
              >
                <Trash2 className="size-3.5" aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-ink-500">尚未配置规则：观察与截图按原有授权路径进行，建议清单不会自动生效。</p>
      )}

      <div className="flex flex-wrap items-end gap-2">
        <label className="text-xs font-semibold text-ink-700">
          应用名模式
          <input
            aria-label="应用名模式"
            value={pattern}
            onChange={(event) => setPattern(event.target.value)}
            placeholder="例如 bank*.exe"
            className="mt-1 block h-9 w-44 rounded-lg border border-ink-950/15 bg-white px-2.5 text-sm focus:border-rail-500 focus:outline-none"
          />
        </label>
        <label className="text-xs font-semibold text-ink-700">
          遮罩模式
          <select
            aria-label="遮罩模式"
            value={mode}
            onChange={(event) => setMode(event.target.value as MaskMode)}
            className="mt-1 block h-9 rounded-lg border border-ink-950/15 bg-white px-2 text-sm focus:border-rail-500 focus:outline-none"
          >
            {(Object.keys(MODE_LABELS) as MaskMode[]).map((value) => (
              <option key={value} value={value}>{MODE_LABELS[value]}</option>
            ))}
          </select>
        </label>
        <Button
          size="sm"
          variant="secondary"
          disabled={busy || !pattern.trim()}
          onClick={() => {
            const next = pattern.trim().toLowerCase();
            void apply(
              { rules: [...info.rules.filter((item) => item.pattern !== next), { pattern: next, mode }] },
              `已保存规则 ${next}。`,
            );
            setPattern("");
          }}
        >
          <Plus className="size-4" aria-hidden="true" /> 添加规则
        </Button>
      </div>

      {pendingSuggestions.length ? (
        <div className="rounded-xl border border-ink-950/10 bg-white/60 p-3">
          <p className="flex items-center gap-1.5 text-xs font-bold text-ink-900">
            <ShieldCheck className="size-4 text-rail-700" aria-hidden="true" />
            建议清单（银行/密码管理器，默认不生效）
          </p>
          <ul className="mt-2 space-y-1 text-xs leading-5 text-ink-600">
            {pendingSuggestions.map((item) => (
              <li key={item.pattern}>
                <code>{item.pattern}</code> → {MODE_LABELS[item.mode]}（{item.category}）
              </li>
            ))}
          </ul>
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            className="mt-2"
            onClick={() => void apply({ apply_suggestions: true }, "已应用建议清单，规则即刻生效。")}
          >
            <EyeOff className="size-4" aria-hidden="true" /> 确认应用建议清单
          </Button>
        </div>
      ) : (
        <p className="text-xs text-ink-500">建议清单已全部应用。</p>
      )}

      {notice ? <p role="status" className="text-xs text-rail-700">{notice}</p> : null}
      {error ? <p role="alert" className="text-xs text-danger-700">{error}</p> : null}
    </div>
  );
}

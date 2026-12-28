import { useState } from "react";
import { request } from "../api";
import { errorMessage } from "../format";
import { Button } from "./Button";
import { DiffPreview, type DiffSummary } from "./LiveOffice";

type Draft = { title: string; text: string; rows: string[][] };
type PlanResult = { diff: DiffSummary; job_id: string; macro_free: boolean; approval_token?: string };

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result ?? "");
      const comma = result.indexOf(",");
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.onerror = () => reject(reader.error ?? new Error("读取文件失败。"));
    reader.readAsDataURL(file);
  });
}

export function DocumentPanel({ draft }: { draft: Draft }) {
  const [busy, setBusy] = useState("");
  const [plan, setPlan] = useState<PlanResult>();
  const [filename, setFilename] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  async function analyze(file: File) {
    setBusy("分析文档变更");
    setStatus("");
    setError("");
    setPlan(undefined);
    try {
      const data = await fileToBase64(file);
      const result = await request<PlanResult>("/documents/plan", {
        method: "POST",
        body: JSON.stringify({
          filename: file.name,
          data,
          edits: { title: draft.title, text: draft.text, rows: draft.rows },
        }),
      });
      setFilename(file.name);
      setPlan(result);
      setStatus("已生成只读差异预览，原件不会被修改。");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  }

  async function approve() {
    if (!plan) return;
    setBusy("等待确认另存");
    setError("");
    try {
      const result = await request<{ output_path: string }>("/documents/save", {
        method: "POST",
        body: JSON.stringify({ job_id: plan.job_id, approved: true, approval: plan.approval_token }),
      });
      setPlan(undefined);
      setStatus("已另存副本：" + result.output_path);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  }

  return <details className="rounded-2xl border border-ink-950/10 bg-white p-3 text-sm leading-6 text-ink-800">
    <summary className="cursor-pointer font-bold text-ink-950">本地文档处理（差异预览与另存副本）</summary>
    <div className="mt-2 space-y-3">
      <p>导入 DOCX / XLSX / CSV / TSV / PDF 原件，只读解析后与当前编辑区比较。原件绝不覆盖，审批后仅另存副本。</p>
      <input aria-label="选择待处理文档" type="file" accept=".docx,.xlsx,.csv,.tsv,.pdf"
        onChange={e => { const file = e.target.files?.[0]; e.target.value = ""; if (file) void analyze(file); }} />
      {filename && plan && <div className="space-y-2 rounded-xl bg-rail-50 p-3">
        <p className="break-all font-semibold">{filename}</p>
        <DiffPreview diff={plan.diff} />
        <p>将另存为副本，原文件保持不变。请核对差异后确认。</p>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => setPlan(undefined)}>放弃</Button>
          <Button size="sm" variant="amber" disabled={!!busy} onClick={approve}>批准另存副本</Button>
        </div>
      </div>}
      {busy && <p role="status" className="text-rail-700">{busy}…</p>}
      {status && <p role="status" className="break-words text-rail-700">{status}</p>}
      {error && <p role="alert" className="break-words text-danger-700">{error}</p>}
    </div>
  </details>;
}
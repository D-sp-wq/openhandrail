import { useState } from "react";
import { FileSpreadsheet, FileText } from "lucide-react";
import { Button } from "./Button";

type OfficeApp = "word" | "excel";
type Content = { text: string; rows: string[][] };
type Selection = Content & {
  app: OfficeApp;
  target: string;
  revision: string;
  canWrite: boolean;
  reason?: string;
};

declare global {
  interface Window {
    handrailLiveOffice?: {
      inspect(app: OfficeApp): Promise<Selection>;
      apply(revision: string, input: { text: string } | { rows: string[][] }): Promise<{ target: string }>;
    };
  }
}

interface Props {
  draft: Content;
  run: (label: string, work: (signal: AbortSignal) => Promise<void>) => Promise<void>;
  onImport: (data: Content) => void;
}

export type DiffSummary = {
  cells_changed: number;
  paragraphs_changed: number;
  rows_added: number;
  rows_removed: number;
  title_changed?: boolean;
  summary: string;
};

export function DiffPreview({ diff }: { diff: DiffSummary }) {
  const chips: { label: string; value: number }[] = [
    { label: "单元格变更", value: diff.cells_changed },
    { label: "段落变更", value: diff.paragraphs_changed },
    { label: "新增行", value: diff.rows_added },
    { label: "删除行", value: diff.rows_removed },
  ];
  return <div className="space-y-2 rounded-xl border border-ink-950/10 bg-white p-3">
    <p className="break-words font-semibold text-ink-950">{diff.summary}</p>
    <div className="flex flex-wrap gap-2 text-xs">
      {chips.map(chip => <span key={chip.label}
        className="rounded-full bg-rail-50 px-2 py-1 text-rail-900">{chip.label} {chip.value}</span>)}
      {diff.title_changed && <span className="rounded-full bg-signal-50 px-2 py-1 text-signal-700">标题已修改</span>}
    </div>
  </div>;
}

function TablePreview({ rows }: { rows: string[][] }) {
  return <div className="max-h-52 overflow-auto rounded-lg bg-white">
    <table className="w-full border-collapse text-left text-xs">
      <tbody>{rows.map((row, i) => <tr key={i}>
        {row.map((value, j) => <td key={j}
          className="min-w-24 max-w-72 whitespace-pre-wrap break-words border border-ink-950/10 p-2">{value}</td>)}
      </tr>)}</tbody>
    </table>
  </div>;
}

export function LiveOffice({ draft, run, onImport }: Props) {
  const [selection, setSelection] = useState<Selection>();
  const [review, setReview] = useState<Content>();
  const [message, setMessage] = useState("");
  const office = window.handrailLiveOffice;
  if (!office) return null;

  const word = selection?.app === "word";
  const data = selection?.rows ?? [];
  const cols = Math.max(0, ...draft.rows.map(row => row.length));
  const rows = draft.rows.map(row => row.concat(Array(cols - row.length).fill("")));
  const fits = word ? !!draft.text.trim() : !!rows.length && rows.length === data.length &&
    cols === data[0]?.length && rows.some(row => row.some(cell => cell.trim()));
  const reviewReady = selection?.canWrite && fits && review === draft;

  function inspect(app: OfficeApp) {
    if (!office) return;
    setSelection(undefined);
    setReview(undefined);
    setMessage("");
    void run("读取 Office 选区", async signal => {
      const current = await office.inspect(app);
      if (!signal.aborted) setSelection(current);
    });
  }

  function apply() {
    if (!office || !selection || !reviewReady) return;
    setSelection(undefined);
    setReview(undefined);
    void run("等待 Office 确认", async signal => {
      const result = await office.apply(selection.revision, word ? { text: draft.text } : { rows });
      if (!signal.aborted) setMessage("已写入并回读 " + result.target + "。请在 Office 中核对。");
    });
  }

  return <details className="rounded-2xl border border-ink-950/10 bg-white p-3 text-sm leading-6 text-ink-800">
    <summary className="cursor-pointer font-bold text-ink-950">连接正在运行的 Word 或 Excel</summary>
    <div className="mt-2 space-y-3">
      <p>在 Word 中选择文字或放置光标，在 Excel 中框选区域，然后返回这里。仅连接 Windows 桌面版。</p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="secondary" onClick={() => inspect("word")}><FileText className="size-4" />读取 Word 选区</Button>
        <Button size="sm" variant="secondary" onClick={() => inspect("excel")}><FileSpreadsheet className="size-4" />读取 Excel 选区</Button>
      </div>
      {selection && <div className="space-y-2 rounded-xl bg-rail-50 p-3">
        <p className="break-all font-semibold">{selection.target}</p>
        {!selection.canWrite && <>
          <p>{selection.reason || "此选区仅供读取。"}</p>
          {word ? <p className="max-h-36 overflow-auto whitespace-pre-wrap break-words">{selection.text}</p>
            : <TablePreview rows={data} />}
          {(word ? !!selection.text : !!data.length) && <Button size="sm" variant="secondary" onClick={() => {
            onImport({ text: selection.text, rows: data });
            setSelection(undefined);
            setMessage("已复制到下方编辑区。写回时请重新选择空白位置。");
          }}>用选区替换编辑区内容</Button>}
        </>}
        {selection.canWrite && <>
          <p>{word ? "仅插入下方正文，标题和表格不写入。"
            : "仅写入下方表格，含表头。请框选同样大小的空白区域，最多 20 行 × 10 列。"}选区两分钟内有效。</p>
          {!fits && <p>{word ? "请先填写文档正文。" :
            `当前选区 ${data.length} × ${data[0]?.length ?? 0}，请核对下方表格的内容和尺寸。`}</p>}
          {reviewReady ? <>
            {word ? <p className="max-h-52 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-white p-2">{draft.text}</p>
              : <TablePreview rows={rows} />}
            <p>将直接修改当前文档。共享文档或开启自动保存时，内容可能同步到云端。</p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" onClick={() => setReview(undefined)}>返回编辑</Button>
              <Button size="sm" variant="amber" onClick={apply}>前往系统确认写入</Button>
            </div>
          </> : <Button size="sm" disabled={!fits} onClick={() => setReview(draft)}>预览写入内容</Button>}
        </>}
      </div>}
      {message && <p role="status" className="break-words text-rail-700">{message}</p>}
    </div>
  </details>;
}

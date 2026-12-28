import { useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUp, FileSpreadsheet, FileText, Globe2, RefreshCw, Upload } from "lucide-react";
import { request } from "../api";
import { errorMessage } from "../format";
import type { ProviderInfo } from "../types";
import { Button } from "./Button";
import { DocumentPanel } from "./DocumentPanel";
import { LiveOffice } from "./LiveOffice";

type Draft = { title: string; text: string; rows: string[][]; truncated?: boolean };
type Proposal = { kind: "click"; id: string } | { kind: "fill"; id: string; text: string }
  | { kind: "scroll"; direction: "up" | "down" };
type Page = Draft & { url: string; revision: string;
  elements: { id: string; role: "button" | "link" | "textbox"; name: string }[] };
type Format = "docx" | "xlsx";

declare global {
  interface Window {
    handrailBrowser?: {
      open(url: string): Promise<Page>;
      inspect(): Promise<Page>;
      act(action: {type: Proposal["kind"]; revision: string; id?: string; text?: string; direction?: string}): Promise<Page>;
    };
    handrailOffice?: { save(kind: Format, data: string): Promise<boolean> };
  }
}

const blank: Draft = {title: "", text: "", rows: []};
const field = "focus-ring min-w-0 rounded-xl border border-ink-950/15 bg-white px-3 py-2 text-sm leading-6 text-ink-950";
const panel = "space-y-4 rounded-[1.5rem] border border-ink-950/10 bg-paper-50 p-5 shadow-sm sm:p-6";
const post = <T,>(path: string, payload: unknown, signal?: AbortSignal) =>
  request<T>(path, {method: "POST", body: JSON.stringify(payload), signal, redirect: "error"});

async function encode(file: File) {
  if (file.size > 4 * 1024 * 1024 || !/\.(docx|xlsx)$/i.test(file.name)) throw new Error("请选 4 MiB 以内的 DOCX 或 XLSX 文件。");
  const bytes = new Uint8Array(await file.arrayBuffer());
  let raw = "";
  for (let i = 0; i < bytes.length; i += 16384) raw += String.fromCharCode(...bytes.subarray(i, i + 16384));
  return btoa(raw);
}

async function save(kind: Format, data: string) {
  if (window.handrailOffice) return window.handrailOffice.save(kind, data);
  const bytes = Uint8Array.from(atob(data), c => c.charCodeAt(0));
  const link = document.createElement("a");
  const type = kind === "docx" ? "wordprocessingml.document" : "spreadsheetml.sheet";
  link.href = URL.createObjectURL(new Blob([bytes], { type: "application/vnd.openxmlformats-officedocument." + type }));
  link.download = "OpenHandrail." + kind;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  return true;
}

function Editor({ draft, onEdit }: { draft: Draft; onEdit: (draft: Draft) => void }) {
  const { rows } = draft;
  const [offset, setOffset] = useState(0);
  const first = offset < rows.length ? offset : 0;
  const columns = Math.max(0, ...rows.map(row => row.length));
  function change(index: number, column: number, value: string) {
    const updated = rows.map((row, i) => {
      if (i !== index) return row;
      const cells = [...row];
      while (cells.length <= column) cells.push("");
      cells[column] = value;
      return cells;
    });
    onEdit({ ...draft, rows: updated });
  }
  return <>
    <input aria-label="文档标题" placeholder="文档标题" value={draft.title} maxLength={120}
      onChange={e => onEdit({ ...draft, title:e.target.value })} className={field + " w-full font-bold"} />
    <textarea aria-label="文档正文" placeholder="粘贴资料、会议记录，或从文件和网页读取…" maxLength={12000}
      value={draft.text} onChange={e => onEdit({ ...draft, text:e.target.value })} rows={5} className={field + " block w-full resize-y"} />
    {!!rows.length && <div className="overflow-x-auto rounded-xl border border-ink-950/10">
      <table className="w-full text-sm">
        <tbody>{rows.slice(first, first + 10).map((row, i) =>
          <tr key={first+i} className={first+i === 0 ? "bg-rail-50 font-bold" : "bg-white"}>
            {Array.from({length:columns}, (_,j) => <td key={j} className="border-b border-r border-ink-950/10">
              <input value={row[j] ?? ""} maxLength={2000} aria-label={`第 ${first+i+1} 行第 ${j+1} 列`}
                className="focus-ring w-full min-w-28 bg-transparent px-3 py-2" onChange={e => change(first+i,j,e.target.value)} />
            </td>)}
            <td><button type="button" className="focus-ring whitespace-nowrap px-3 text-xs text-ink-500"
              aria-label={`移除第 ${first+i+1} 行`} onClick={() => onEdit({...draft,rows:rows.filter((_,k)=>k!==first+i)})}>移除</button></td>
          </tr>)}</tbody>
      </table>
    </div>}
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="secondary" disabled={rows.length >= 250} onClick={() => {
        setOffset(Math.floor(rows.length/10)*10);
        onEdit({...draft, rows:[...rows,Array(columns || 2).fill("")]});
      }}>{rows.length ? "添加行" : "添加表格"}</Button>
      {!!rows.length && <Button size="sm" variant="secondary" disabled={columns >= 32}
        onClick={() => onEdit({...draft,rows:rows.map(row=>row.concat(Array(columns+1-row.length).fill("")))})}>添加列</Button>}
      {rows.length > 10 && <>
        <Button variant="ghost" size="sm" disabled={!first} onClick={() => setOffset(first-10)}>上页</Button>
        <Button variant="ghost" size="sm" disabled={first+10>=rows.length} onClick={() => setOffset(first+10)}>下页</Button>
      </>}
      <span className="ml-auto text-xs text-ink-500">{draft.text.length} 字 · {rows.length} 行</span>
    </div>
  </>;
}

interface Props { active: boolean; providers: ProviderInfo[]; onSettings: (id: string) => void }

export function Workbench({active, providers, onSettings}: Props) {
  const browser = window.handrailBrowser;
  const [url,setUrl] = useState("");
  const [page,setPage] = useState<Page>();
  const [goal,setGoal] = useState("");
  const [draft,setDraft] = useState<Draft>(blank);
  const [original,setOriginal] = useState<Draft>();
  const [progress,setProgress] = useState<string[]>([]);
  const [proposal,setProposal] = useState<Proposal>();
  const [busy,setBusy] = useState("");
  const [error,setError] = useState("");
  const [status,setStatus] = useState("");
  const [controls,setControls] = useState(false);
  const [selected,setSelected] = useState("");
  const [review,setReview] = useState(false);
  const [manual,setManual] = useState("");
  const [fill,setFill] = useState("");
  const upload = useRef<HTMLInputElement>(null);
  const job = useRef<AbortController | null>(null);
  const available = providers.filter(p=>p.id !== "demo" && p.config.configured && Number.isInteger(p.config.revision));
  const provider = available.find(p=>p.id === selected);
  const destination = JSON.stringify([provider?.id,provider?.config]);
  const target = page?.elements.find(e=>e.id===manual);

  function cancel() {
    job.current?.abort();
    job.current = null;
    setBusy("");
    setProposal(undefined);
    setReview(false);
  }
  useEffect(() => { cancel(); return () => job.current?.abort(); }, [active,destination]);
  useEffect(() => { if (!selected && available.length) setSelected(available[0].id); }, [available,selected]);
  if (!active) return null;

  async function run(label:string, work:(signal: AbortSignal)=>Promise<void>) {
    if (job.current) return;
    const controller = new AbortController();
    job.current = controller;
    setBusy(label); setStatus(""); setError(""); setReview(false); setProposal(undefined);
    try { await work(controller.signal); }
    catch (e) { if (!controller.signal.aborted) setError(errorMessage(e)); }
    finally { if (job.current === controller) { job.current = null; setBusy(""); } }
  }
  function replaceSource(next: Draft, snapshot?: Page) {
    setOriginal(draft === blank ? undefined : draft);
    setDraft({title:next.title, text:next.text, rows:next.rows, truncated:next.truncated});
    setPage(snapshot);
    setFill(""); setManual("");
    if (!snapshot) setControls(false);
    setReview(false); setProposal(undefined);
  }
  function capture(open: boolean) {
    if (!browser) return;
    void run("读取网页",async signal => {
      const next = await (open ? browser.open(url.trim()) : browser.inspect());
      if (signal.aborted) return;
      replaceSource(next, next);
      if (open) { setProgress([]); setControls(false); }
    });
  }
  function describe(action: Proposal) {
    if (action.kind === "scroll") return action.direction === "up" ? "向上滚动" : "向下滚动";
    const name = page?.elements.find(e=>e.id===action.id)?.name;
    return action.kind === "fill" ? `填写「${name}」` : `点击「${name}」`;
  }
  function act(action: Proposal) {
    if (!browser || !page) return;
    const {kind,...args} = action;
    const revision = page.revision;
    const summary = describe(action);
    setPage(undefined);
    void run("等待网页确认", async signal => {
      const next = await browser.act({...args,type:kind,revision});
      if (signal.aborted) return;
      replaceSource(next,next);
      setProgress(old=>[...old,summary.slice(0,240)].slice(-8));
      setStatus("已重新读取网页。请核对结果后再继续。");
    });
  }
  function plan() {
    if (!provider) return;
    void run("整理中", async signal => {
      const response = await post<Proposal | (Draft & {kind:"document"})>("/workbench/plan",{
        provider_id:provider.id,revision:provider.config.revision,goal,confirm:true,
        source:{title:draft.title,text:draft.text,rows:draft.rows},
        ...(page && controls ? {browser:true, elements:page.elements,progress} : {}),
      },signal);
      if (signal.aborted) return;
      if (response.kind === "document") {
        replaceSource(response); setProgress([]);
        setStatus("已生成可编辑草稿。请核对内容和数字后再导出。");
      } else setProposal(response);
    });
  }
  function download(kind: Format) {
    void run("生成文件",async signal=>{
      const result = await post<{data:string}>("/office/write",{...draft,kind},signal);
      if (signal.aborted) return;
      const saved = await save(kind,result.data);
      if (!signal.aborted) setStatus(saved ? (window.handrailOffice ? "已另存新文件。" : "已请求下载文件。") : "已取消保存。");
    });
  }
  const canExport = !!(draft.text.trim() || draft.rows.length);
  return <section aria-label="网页与文档工作区" className="space-y-5 pb-10">
    <fieldset disabled={!!busy || review} className={panel}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-ink-950">整理资料</h2>
          <p className="mt-1 text-xs leading-5 text-ink-500">先在本机编辑，选择发送后模型才会收到内容。</p>
        </div>
        <input ref={upload} type="file" aria-label="选择 Office 文件" hidden accept=".docx,.xlsx" onChange={e=>{
          const file = e.target.files?.[0]; e.target.value = "";
          if (file) void run("读取文件",async signal=>{
            const source=await post<Draft>("/office/read",{filename:file.name,data:await encode(file)},signal);
            if (signal.aborted) return;
            replaceSource(source); setProgress([]);
            setStatus("已读取静态正文和表格。原文件不会被改写。");
          });
        }} />
        <Button variant="secondary" size="sm" onClick={()=>upload.current?.click()}><Upload className="size-4"/>导入 Word / Excel</Button>
      </div>

      {browser ? <div className="rounded-2xl bg-rail-50/80 p-3">
        <div className="flex flex-wrap gap-2">
          <input type="url" aria-label="网页地址" placeholder="https://…" value={url}
            className={field + " grow basis-48"} onChange={e=>setUrl(e.target.value)} />
          <Button variant="primary" disabled={!url.trim()} onClick={()=>capture(true)}><Globe2 className="size-4"/>打开独立网页</Button>
          <Button variant="ghost" onClick={()=>capture(false)}><RefreshCw className="size-4"/>重新读取</Button>
        </div>
        <p className="mt-2 break-all text-xs leading-5 text-rail-900">{page?.url ??
          "仅浏览公开网页。每次打开使用独立会话，读取结果将替换当前资料。"}</p>
        {page && <details className="mt-2 text-sm text-ink-800">
          <summary className="cursor-pointer font-semibold">网页操作 · {page.elements.length} 个可用控件</summary>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button variant="secondary" size="sm" onClick={()=>act({kind:"scroll",direction:"up"})}><ArrowUp className="size-4"/>上滚</Button>
            <Button variant="secondary" size="sm" onClick={()=>act({kind:"scroll",direction:"down"})}><ArrowDown className="size-4"/>下滚</Button>
            <select aria-label="网页控件" className={field + " w-full"} value={manual} onChange={e=>{setManual(e.target.value);setFill("");}}>
              <option value="">选择网页上的控件</option>
              {page.elements.map(e=><option key={e.id} value={e.id}>{e.id} · {e.name}</option>)}
            </select>
            {target?.role==="textbox" && <input aria-label="待填写文字" className={field+" grow"} placeholder="请勿输入敏感信息"
              maxLength={500} value={fill} onChange={e=>setFill(e.target.value)} />}
            {target && <Button variant="secondary" size="sm" disabled={target.role==="textbox" && !fill.trim()}
              onClick={()=>act(target.role==="textbox"?{kind:"fill",id:target.id,text:fill}:{kind:"click",id:target.id})}>核对网页操作</Button>}
          </div>
        </details>}
      </div> : <p className="text-xs text-ink-500">桌面版另支持从独立浏览窗口读取网页正文和表格。</p>}

      <LiveOffice draft={draft} run={run} onImport={data => {
        replaceSource({ title: "", ...data });
        setProgress([]); setError(""); setStatus("");
      }} />
      <DocumentPanel draft={{ title: draft.title, text: draft.text, rows: draft.rows }} />
      <Editor key={page?.revision} draft={draft} onEdit={v=>{setDraft(v);setProposal(undefined);setStatus("");}} />
      {draft.truncated && <p role="alert" className="text-sm text-signal-700">仅导入了部分内容，请核对行数、工作表和正文后使用。</p>}
      <div className="flex flex-wrap items-center gap-2">
        {original && <Button size="sm" variant="ghost" onClick={()=>{
          replaceSource(original);setOriginal(undefined);setProgress([]);setStatus("已还原上一份资料。");
        }}>还原上一份</Button>}
        <div className="ml-auto flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" disabled={!canExport} onClick={()=>download("docx")}><FileText className="size-4"/>导出 Word</Button>
          <Button size="sm" variant="secondary" disabled={!canExport} onClick={()=>download("xlsx")}><FileSpreadsheet className="size-4"/>导出 Excel</Button>
        </div>
      </div>
    </fieldset>

    <div className={panel}>
      <fieldset className="space-y-3" disabled={!!busy || review}>
        <label className="block font-bold text-ink-950" htmlFor="work-goal">让模型处理</label>
        <textarea id="work-goal" value={goal} maxLength={2000} rows={2} onChange={e=>{setGoal(e.target.value);setProposal(undefined);}}
          placeholder="例如，按项目汇总进展，写一份周报并列出负责人和待办事项。" className={field+" w-full"} />
        <div className="flex flex-wrap items-center gap-2">
          <select aria-label="工作区模型" className={field+" grow basis-44"} value={provider?.id ?? ""} onChange={e=>setSelected(e.target.value)}>
            <option value="" disabled>选择已配置的模型</option>
            {available.map(p=><option value={p.id} key={p.id}>{p.display_name} · {p.config.model}</option>)}
          </select>
          <Button variant="secondary" onClick={()=>onSettings(provider?.id ?? "openai-compatible")}>配置模型</Button>
          <Button variant="amber" disabled={!provider || !goal.trim()} onClick={()=>{setProposal(undefined);setReview(true);}}>核对发送内容</Button>
        </div>
        {page && <label className="flex items-start gap-2 text-sm text-ink-700">
          <input className="mt-1" type="checkbox" checked={controls} onChange={e=>{setControls(e.target.checked);setProposal(undefined);}} />
          允许建议网页操作。每步需确认，最多 8 步，之后只整理文档。
        </label>}
      </fieldset>
      {review && provider && <section className="space-y-3 rounded-2xl border border-signal-500/30 bg-signal-50 p-4 text-sm leading-6">
        <h3 className="font-bold">允许本次发送资料吗？</h3>
        <p className="break-all">{provider.config.model} · {provider.config.base_url}</p>
        <p>本次会发送处理要求、上方标题、正文和全部 {draft.rows.length} 行表格{page && controls ? "，以及可用控件和操作记录" : ""}。数据可能离开本机，请先移除敏感信息。</p>
        {page && controls && <details><summary className="cursor-pointer">核对控件和操作记录</summary>
          <ul className="max-h-36 overflow-auto break-words">{[...progress,...page.elements.map(e=>e.id+" · "+e.role+" · "+e.name)]
            .map((item,i)=><li key={i}>{item}</li>)}</ul></details>}
        <div className="flex justify-end gap-2"><Button size="sm" variant="ghost" onClick={cancel}>取消</Button>
          <Button size="sm" variant="amber" onClick={plan}>仅本次允许发送</Button></div>
      </section>}
      {page && proposal && <div className="space-y-2 rounded-xl bg-rail-50 p-4 text-sm">
        <p className="break-words">模型建议 · {describe(proposal)}</p>
        {proposal.kind==="fill" && <p className="break-all font-mono">{proposal.text}</p>}
        <div className="flex justify-end gap-2">
          <Button size="sm" variant="ghost" onClick={()=>setProposal(undefined)}>忽略</Button>
          <Button size="sm" onClick={()=>act(proposal)}>前往网页核对</Button>
        </div>
      </div>}
      <div role="status" className="flex items-center justify-between gap-2 text-sm text-rail-700">
        {busy ? busy+"…" : status}
        {busy==="整理中" && <Button size="sm" variant="secondary" onClick={cancel}>停止等待</Button>}
      </div>
      {error && <p role="alert" className="break-words text-sm text-danger-700">{error}</p>}
    </div>
  </section>;
}

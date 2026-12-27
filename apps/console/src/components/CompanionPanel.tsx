import { useEffect, useRef, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import type { Device, DeviceList, PairingQR } from "../../../../packages/shared-contracts/mobile";
import { api } from "../api";
import { errorMessage } from "../format";
import { Button } from "./Button";
import { Badge } from "./Badge";

const choices = { control_task: "暂停、继续与停止", approve_action: "逐次审批" };

function DeviceRow({ device, run, busy, list }: {
  list: DeviceList;
  device: Device;
  run: (op: "confirm" | "revoke", id: string, scopes?: string[]) => void;
  busy: boolean;
}) {
  const [extra, setExtra] = useState<string[]>([]);
  const pending = !device.scopes.length;
  const available: Record<string, string> = { ...choices };
  if (list.stream_enabled) available.view_desktop_stream = "请求主屏连续画面 · 每次需本机确认，包含其他窗口和通知";
  if (list.desktop_apps?.length) available.desktop_control = "真实桌面 · " + list.desktop_apps.join("、");
  if (list.preview_apps?.length) available.view_screen_preview = "可截取窗口与读取 OCR · " + list.preview_apps.join("、");
  return (
    <div className="mt-4 space-y-2 border-t border-ink-950/10 pt-4">
      <div className="flex flex-wrap items-center gap-2">
        <strong className="break-all">{device.name}</strong>
        {list.stream_owner === device.id && <Badge tone="red">主屏共享请求或进行中</Badge>}
        <Badge tone={device.online ? "green" : "slate"}>{device.online ? "在线" : "离线"}</Badge>
        <code>{device.fingerprint}</code>
      </div>
      {pending ? <>
        <p>请核对手机上显示的 16 位指纹。默认允许查看和提交该手机的沙盒任务。</p>
        {Object.entries(available).map(([scope, label]) => (
          <label key={scope} className="flex min-h-9 items-center gap-2">
            <input type="checkbox" checked={extra.includes(scope)} onChange={e => {
              if (scope === "desktop_control" && e.target.checked) {
                setExtra([...new Set([...extra, "control_task", scope])]);
              } else if (scope === "control_task" && !e.target.checked) {
                setExtra(extra.filter(x => x !== scope && x !== "desktop_control"));
              } else setExtra(e.target.checked ? [...extra, scope] : extra.filter(x => x !== scope));
            }} />
            {label}
          </label>
        ))}
        {extra.includes("desktop_control") && <p className="font-semibold text-danger-700">
          {extra.includes("approve_action") ? "该手机可以自行逐步批准已注册应用的切换、输入和按钮点击。" : "真实动作需在电脑逐步批准，请在目标窗口保持前台时操作。"}
        </p>}
      </> : <p>查看与提交 {Object.entries(available).filter(([s]) => device.scopes.includes(s)).map(([, label]) => " · " + label)} · {new Date(device.expires_at * 1000).toLocaleTimeString()} 到期</p>}
      <div className="flex gap-2">
        {pending && <Button disabled={busy} size="sm" onClick={() => run("confirm", device.id, extra)}>确认配对</Button>}
        <Button disabled={busy} size="sm" variant="danger" onClick={() => run("revoke", device.id)}>{pending ? "拒绝" : "撤销设备"}</Button>
      </div>
    </div>
  );
}

export function CompanionPanel() {
  const [list, setList] = useState<DeviceList>();
  const [qr, setQR] = useState<PairingQR>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const generation = useRef(0);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      const n = generation.current;
      try {
        const state = await api.devices();
        if (!cancelled && n === generation.current) {
          setError("");
          setList(state);
          if (!state.pairing || !state.online) setQR(undefined);
        }
      } catch (err) {
        if (!cancelled && n === generation.current) {
          setError(errorMessage(err));
          setList(undefined);
          setQR(undefined);
        }
      }
      if (!cancelled) timer = setTimeout(refresh, 1800);
    }
    void refresh();
    return () => { cancelled = true; clearTimeout(timer); };
  }, []);

  async function update(op: "confirm" | "revoke" | "pair" | "cancel", id?: string, scopes?: string[]) {
    setBusy(true);
    setError("");
    generation.current++;
    try {
      if (op === "pair") setQR((await api.pair()).qr);
      else setList(await api.manageDevice(op, { id, scopes }));
      if (op === "cancel") setQR(undefined);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      generation.current++;
      setBusy(false);
    }
  }

  return (
    <section aria-label="手机伴侣" className="mt-4 border-t border-ink-950/10 pt-4">
      <h3 className="font-bold text-ink-950">手机伴侣 · {list?.desktop_apps?.length ? "可单独授予真实桌面权限" : "仅限沙盒"}</h3>
      {list && <p className="my-2 break-all">{list.online ? list.origin : "手机网关离线"}</p>}
      {error && <p role="alert" className="text-danger-700">{error}</p>}
      {qr ? <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="secondary" size="sm" disabled={busy} onClick={() => void update("cancel")}>取消配对码</Button>
          <p>{new Date(qr.expires_at * 1000).toLocaleTimeString()} 失效</p>
        </div>
        <QRCodeSVG value={JSON.stringify(qr)} size={256} marginSize={4} className="h-auto max-w-full" title="一次性手机配对码" />
        <details className="text-sm">
          <summary className="cursor-pointer">无法扫码</summary>
          <p className="my-2 text-danger-700">这段信息包含一次性票据。仅传给自己的手机，使用后清除剪贴板。</p>
          <textarea readOnly aria-label="一次性配对信息" className="w-full rounded border p-2 font-mono text-xs"
            rows={4} value={JSON.stringify(qr)} onFocus={event => event.currentTarget.select()} />
        </details>
      </div> :
        <Button size="sm" disabled={busy || !list?.online} onClick={() => void update("pair")}>添加手机</Button>}
      {list?.devices.map(device => <DeviceRow key={device.id} list={list} device={device} run={update} busy={busy} />)}
    </section>
  );
}

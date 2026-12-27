import { useEffect, useMemo, useRef, useState } from "react";
import { Alert, AppState, Image, Linking, Platform, Text, View } from "react-native";
import { CameraView, useCameraPermissions } from "expo-camera";
import * as SecureStore from "expo-secure-store";
import { MobileError, mobileClient, parseQR, type Action, type Entry, type Session } from "../../packages/mobile-api-client";
import { notepadDraft, type Device, type PairingQR, type Target, type WindowFrame } from "../../packages/shared-contracts/mobile";
import type { ExecutionMode, Task, TaskSummary } from "../../packages/shared-contracts/task";
import { transport } from "./transport";
import { LiveDesktop } from "./LiveDesktop";
import { Button, Field, Panel, message, styles as s } from "./ui";

const storage = "handrail.device.v1";
const labels = { queued: "排队中", planning: "规划中", running: "执行中", paused: "已暂停",
  waiting_approval: "等待审批", completed: "已结束", failed: "失败", stopped: "已停止" };
const modes = { dry_run: "演练", act: "执行", guide: "指导" };
const commands = { pause: "暂停", resume: "继续", stop: "停止", approve_once: "批准一次", reject: "拒绝" };
const verification = { verified: "已验证", unverified: "未验证", dry_run: "演练完成",
  guide_only: "仅指导", not_applicable: "无需验证" };

export function Companion({ active }: { active: boolean }) {
  const [session, setSession] = useState<Session>();
  const [loaded, setLoaded] = useState(false);
  const [permission, ask] = useCameraPermissions();
  const [scanning, scan] = useState(false);
  const [manual, enter] = useState(false);
  const [code, setCode] = useState("");
  const [qr, setQR] = useState<PairingQR>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [foreground, setForeground] = useState(AppState.currentState === "active");
  const scanned = useRef(false);
  useEffect(() => {
    const subscription = AppState.addEventListener("change", state => {
      setForeground(state === "active");
      if (state !== "active") setCode("");
    });
    void SecureStore.getItemAsync(storage).then(value => {
      if (value) setSession(JSON.parse(value));
    }).catch(() => setError("无法读取配对凭据。")).finally(() => setLoaded(true));
    return () => subscription.remove();
  }, []);

  async function pair(code: PairingQR) {
    setBusy(true);
    setError("");
    try {
      const { origin, desktop, platform, instance, ticket } = code;
      const link = { origin, desktop, platform, instance, seed: transport.random(32), deviceId: "" };
      const { device } = await mobileClient(link, transport).claim(ticket, Platform.OS + " 手机");
      link.deviceId = device.id;
      await SecureStore.setItemAsync(storage, JSON.stringify(link), { keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY });
      setSession(link);
      setQR(undefined);
    } catch (e) { setError(message(e)); }
    finally { setBusy(false); }
  }

  async function forget() {
    try {
      await SecureStore.deleteItemAsync(storage);
      setSession(undefined);
      setError("");
    } catch { setError("无法删除本机凭据，请重试。"); }
  }

  if (!loaded) return <Text style={s.hint}>正在读取配对信息…</Text>;
  return <>
    {error && <Text style={s.error}>{error}</Text>}
    {session ? <Remote session={session} active={active && foreground} forget={forget} /> : <>
      <Text style={s.heading}>连接你的电脑</Text>
      <Text style={s.body}>在电脑上打开「安全与环境」，选择「添加手机」。请确认手机可访问配对码中的 HTTPS 地址。</Text>
      <Panel>
        {scanning && active && foreground && permission?.granted ?
          <CameraView style={{ height: 270, borderRadius: 14 }} barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
            onBarcodeScanned={({ data }) => {
              if (scanned.current) return;
              scanned.current = true;
              scan(false);
              try { setQR(parseQR(data)); } catch (e) { setError(message(e)); }
            }} /> : qr ? <>
              <Text style={s.title}>{qr.desktop} · {qr.platform}</Text>
              <Text style={s.body}>{qr.origin}</Text>
              <Text selectable style={s.hint}>二维码标注的证书指纹 · {qr.fingerprint}</Text>
              <Text style={s.hint}>请核对电脑和域名。连接使用系统信任的 HTTPS 证书。</Text>
              <Button title="请求配对" disabled={busy} onPress={() => pair(qr)} />
            </> : manual ? <>
              <Text style={s.title}>粘贴配对信息</Text>
              <Text style={s.hint}>在电脑配对码下方展开「无法扫码」，通过可信方式传到本机。请勿转发给他人。</Text>
              <Field accessibilityLabel="一次性配对信息" placeholder="粘贴完整配对信息" secureTextEntry
                autoComplete="off" maxLength={1600} value={code} onChangeText={setCode} />
              <Button title="核对配对信息" disabled={!code} onPress={() => {
                try { setQR(parseQR(code.trim())); enter(false); setError(""); }
                catch (e) { setError(message(e)); }
                finally { setCode(""); }
              }} />
              <Button tone="quiet" title="返回扫码" onPress={() => { enter(false); setCode(""); }} />
            </> : <>
              <Text style={s.title}>扫码配对</Text>
              <Text style={s.hint}>仅在扫码时使用相机。单次授权最多 8 小时，电脑可随时撤销。</Text>
              {permission && !permission.granted && !permission.canAskAgain ?
                <Button title="打开系统权限设置" onPress={() => void Linking.openSettings().catch(e => setError(message(e)))} /> :
              <Button title="打开相机" onPress={async () => {
                setError("");
                try {
                  if (!(permission?.granted || (await ask()).granted)) return setError("请在系统设置中允许使用相机。");
                  scanned.current = false;
                  scan(true);
                } catch { setError("无法打开相机。"); }
              }} />}
              <Button tone="quiet" title="无法扫码，手动配对" onPress={() => { enter(true); setError(""); }} />
            </>}
        {(scanning || qr) && <Button title="取消" tone="quiet" disabled={busy} onPress={() => { scan(false); setQR(undefined); }} />}
      </Panel>
      <Text style={s.hint}>默认使用沙盒。只有电脑单独授权后，才可查看窗口或请求真实操作。</Text>
    </>}
  </>;
}

function Preview({ apps, client, draft }: {
  apps: string[]; client: ReturnType<typeof mobileClient>; draft?: (goal: string) => void;
}) {
  const [frame, show] = useState<WindowFrame>();
  const [busy, setBusy] = useState(false);
  const [error, report] = useState("");
  async function capture() {
    setBusy(true); report(""); show(undefined);
    try { show(await client.preview()); }
    catch (e) { report(message(e)); }
    finally { setBusy(false); }
  }
  const goal = notepadDraft(frame);
  return <Panel>
    <Text style={s.title}>前台窗口 · 单次预览</Text>
    <Text style={s.hint}>仅允许 {apps.join("、")}。本次截图和文字将在电脑上处理后传回手机。</Text>
    <Button title={busy ? "正在获取…" : "截取当前窗口并识别"} disabled={busy} onPress={capture} tone="quiet" />
    {error && <Text style={s.error}>{error}</Text>}
    {frame && <>
      <Image resizeMode="contain" accessibilityLabel="窗口截图" source={{ uri: "data:image/jpeg;base64," + frame.jpeg }}
        style={{ width: "100%", aspectRatio: frame.width / frame.height, maxHeight: 360 }} />
      <Text style={s.hint}>{frame.app} · {frame.width} × {frame.height} · 遮罩 {frame.mask_count} 处</Text>
      <Text selectable style={s.body}>{frame.text || (frame.status === "unavailable" ? "系统 OCR 不可用" : "未识别到文字")}</Text>
      {draft && !!goal && <>
        <Text style={s.hint}>请核对识别结果。提交草稿后，文字将保存在电脑任务历史中。</Text>
        <Button title="填入真实桌面演练草稿" tone="quiet" onPress={() => { draft(goal); show(undefined); }} />
      </>}
      <Button title="清除预览" tone="quiet" onPress={() => show(undefined)} />
    </>}
  </Panel>;
}

function Remote({ session, active, forget }: { session: Session; active: boolean; forget: () => Promise<void> }) {
  const client = useMemo(() => mobileClient(session, transport), [session]);
  const [device, setDevice] = useState<Device>();
  const [online, setOnline] = useState(false);
  const [network, setNetwork] = useState("");
  const [error, setError] = useState("");
  const [tasks, setTasks] = useState<TaskSummary[]>([]);
  const [selected, select] = useState("");
  const [task, setTask] = useState<Task>();
  const [events, setEvents] = useState<Entry[]>([]);
  const [goal, setGoal] = useState("");
  const [mode, setMode] = useState<ExecutionMode>("dry_run");
  const [target, setTarget] = useState<Target>("sandbox");
  const [apps, setApps] = useState<string[]>([]);
  const [previewApps, setPreviewApps] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [revision, refresh] = useState(0);
  const submission = useRef({ goal: "", mode, target, key: "" });
  const generation = useRef(0);

  useEffect(() => {
    if (!active) { setOnline(false); return; }
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    let cursor = 0;
    async function poll() {
      const current = generation.current;
      const valid = () => !stopped && current === generation.current;
      try {
        const { device: d, desktop_apps, preview_apps } = await client.status();
        if (!valid()) return;
        setApps(desktop_apps ?? []);
        setPreviewApps(preview_apps ?? []);
        setDevice(d);
        if (d.scopes.length) {
          if (selected) {
            const detail = await client.detail(selected, cursor);
            if (!valid()) return;
            setTask(detail.task);
            const reset = cursor === 0;
            setEvents(previous => reset ? detail.events : [...previous, ...detail.events]);
            cursor = detail.next_cursor;
          } else {
            const result = await client.list();
            if (!valid()) return;
            setTasks(result.tasks);
          }
        }
        setNetwork("");
        setOnline(true);
      } catch (e) {
        if (valid()) {
          setNetwork(message(e)); setOnline(false);
          if (e instanceof MobileError && e.code === "DEVICE_REVOKED") {
            setDevice(undefined); setTasks([]); setTask(undefined); setEvents([]);
            stopped = true;
          }
        }
      } finally {
        if (!stopped) timer = setTimeout(poll, 2000);
      }
    }
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [client, active, selected, revision]);

  function open(id: string) {
    generation.current++;
    setTask(undefined); setEvents([]); setError(""); select(id);
  }

  async function execute(action?: Action) {
    const current = ++generation.current;
    setBusy(true); setError("");
    try {
      if (action && task) {
        const result = await client.command(action, task);
        if (current === generation.current) setTask(result.task);
      } else {
        if (submission.current.goal !== goal || submission.current.mode !== mode ||
            submission.current.target !== target || !submission.current.key)
          submission.current = { goal, mode, target, key: transport.random(16) };
        const result = await client.submit(goal, mode, submission.current.key, target);
        submission.current.key = "";
        setTarget("sandbox"); setMode("dry_run");
        setGoal("");
        open(result.task.id);
        setTask(result.task);
      }
    } catch (e) { if (current === generation.current) setError(message(e)); }
    finally { setBusy(false); refresh(n => n + 1); }
  }

  const allowed = (scope: string) => device?.scopes.includes(scope);
  const pending = task?.pending_approval;
  const expired = pending && Date.parse(pending.expires_at) <= Date.now();
  const control = (op: Action) => <Button title={commands[op]} key={op}
    tone={op === "stop" || op === "reject" ? "danger" : "primary"}
    disabled={op !== "stop" && (busy || !online || !!expired)} onPress={() => execute(op)} />;

  return <>
    <View style={{ gap: 5 }}>
      <Text style={s.label}>{online ? "在线" : "连接未确认"} · {session.platform} · {allowed("desktop_control") ? "可请求真实操作" : "沙盒任务"}</Text>
      <Text style={s.heading}>{session.desktop}</Text>
      <Text style={s.hint}>{session.origin} · 手机指纹 {client.fingerprint}</Text>
    </View>
    {network && <Text style={s.error}>{network} 下方为上次已知状态。</Text>}
    {error && <Text style={s.error}>{error}</Text>}
    {!device?.scopes.length ? <Text style={s.body}>请在电脑上核对手机指纹并确认授权。</Text> :
      selected ? <>
        <Button title="返回最近任务" tone="quiet" disabled={busy} onPress={() => open("")} />
        {task && <>
          <Panel>
            {task.driver_id === "windows-input" && <Text style={s.error}>真实 Windows 任务 · 请保持连接，离线 15 秒将停止后续动作</Text>}
            <Text style={s.label}>{labels[task.status]} · {task.current_step}/{task.total_steps} · {verification[task.verification]}</Text>
            <Text style={s.title}>{task.goal}</Text>
            {allowed("control_task") && !["completed", "failed", "stopped"].includes(task.status) &&
              <View style={s.row}>
                {["running", "planning"].includes(task.status) && control("pause")}
                {task.status === "paused" && control("resume")}
                {control("stop")}
              </View>}
            {!!(task.error_message || task.result_summary) && <Text style={s.body}>{task.error_message || task.result_summary}</Text>}
          </Panel>
          {pending && <Panel>
            <Text style={s.label}>等待审批 · {pending.risk}</Text>
            <Text style={s.title}>{pending.title}</Text>
            <Text style={s.body}>{pending.action_summary}</Text>
            <Text selectable style={s.hint}>{JSON.stringify(pending.action)}</Text>
            <Text style={s.hint}>{pending.reasons.join(" ")} · {expired ? "已过期" : new Date(pending.expires_at).toLocaleTimeString() + " 到期"}</Text>
            {allowed("approve_action") ? <View style={s.row}>{control("approve_once")}{control("reject")}</View> :
              <Text style={s.hint}>请在电脑上审批。</Text>}
          </Panel>}
          <Panel>
            <Text style={s.title}>步骤与事件</Text>
            {task.plan.map(step => <View style={s.divider} key={step.index}>
              <Text style={s.body}>{step.index + 1}. {step.title}</Text>
              <Text style={s.hint}>{step.result_summary || step.action_summary}</Text>
            </View>)}
            {events.map(e => <Text style={s.hint} key={e.seq}>{new Date(e.timestamp).toLocaleTimeString()} · {e.type}</Text>)}
          </Panel>
        </>}
      </> : <>
        <Panel>
          <Text style={s.title}>新建桌面任务</Text>
          {allowed("desktop_control") && <View style={s.row}>
            <Button title="沙盒" disabled={busy} onPress={() => setTarget("sandbox")} tone={target === "sandbox" ? "primary" : "quiet"} />
            <Button title="真实 Windows" disabled={busy} onPress={() => { setTarget("desktop"); setMode("dry_run"); }}
              tone={target === "desktop" ? "danger" : "quiet"} />
          </View>}
          {target === "desktop" && <>
            <Text style={s.error}>授权应用 · {apps.join("、")}。每步须审批，请保持手机前台在线。</Text>
            {apps.filter(a => !["notepad","charmap","mspaint"].includes(a)).map(a =>
              <Button key={a} title={"加入步骤 · " + a} disabled={busy} tone="quiet"
                onPress={() => setGoal(g => g + (g ? "，然后" : "") + "打开" + a)} />)}
            <Text style={s.hint}>可在自定义别名后加「并输入“内容”」或「并向“控件名”输入“内容”」。最后一步支持「并点击“按钮名”」。</Text>
            {apps.includes("notepad") && <Button tone="quiet" disabled={busy} title="填入示例" onPress={() =>
              setGoal((apps.includes("charmap") ? "打开字符映射表，然后" : "") + "打开记事本并输入“周五复盘”")} />}
          </>}
          <Field multiline accessibilityLabel="任务目标" value={goal} onChangeText={setGoal} maxLength={2000} editable={!busy}
            placeholder={target === "desktop" ? "例如，打开记事本并输入“周五复盘”" : "例如，用计算器计算 12 × 7"} />
          <View style={s.row}>{(Object.keys(modes) as ExecutionMode[]).map(m =>
            <Button key={m} title={modes[m]} tone={mode === m ? "primary" : "quiet"} disabled={busy} onPress={() => setMode(m)} />)}</View>
          <Button title={target === "desktop" ? "提交真实桌面任务" : "提交沙盒任务"}
            disabled={busy || !online || !goal.trim()} onPress={() => execute()} />
          <Text style={s.hint}>{allowed("control_task") ? "可远程控制" : "需在电脑上停止"} · {allowed("approve_action") ? "可逐次审批" : "需在电脑上审批"}</Text>
        </Panel>
        <Text style={s.title}>最近任务</Text>
        {!tasks.length && <Text style={s.hint}>这里仅显示本次配对期间从这台手机提交的任务。</Text>}
        {tasks.map(t => <Panel key={t.id}>
          <Text style={s.label}>{t.driver_id === "windows-input" ? "真实 Windows" : "沙盒"} · {modes[t.mode]}</Text>
          <Text style={s.body} numberOfLines={2}>{t.goal}</Text>
          <Button tone="quiet" title={labels[t.status] + " · 查看详情"} onPress={() => open(t.id)} />
        </Panel>)}
      </>}
    {active && online && allowed("view_desktop_stream") && <LiveDesktop client={client} />}
    {active && online && allowed("view_screen_preview") && <Preview key={selected} apps={previewApps} client={client}
      draft={!selected && !busy && !goal && allowed("desktop_control") && apps.includes("notepad") ? value => {
        setMode("dry_run"); setTarget("desktop"); setGoal(value);
      } : undefined} />}
    <Button title="断开并撤销" tone="quiet" disabled={busy} onPress={async () => {
      try { await client.disconnect(); await forget(); }
      catch { Alert.alert("未确认撤销", "仅删除本机凭据后，请在电脑上撤销设备。", [
        { text: "取消" }, { text: "仅删除凭据", style: "destructive", onPress: forget },
      ]); }
    }} />
  </>;
}

import { useEffect, useMemo, useRef, useState } from "react";
import { Alert, AppState, Platform, Text, View } from "react-native";
import { CameraView, useCameraPermissions } from "expo-camera";
import * as SecureStore from "expo-secure-store";
import { MobileError, mobileClient, parseQR, type Action, type Entry, type Session } from "../../packages/mobile-api-client";
import type { Device, PairingQR } from "../../packages/shared-contracts/mobile";
import type { ExecutionMode, Task, TaskSummary } from "../../packages/shared-contracts/task";
import { transport } from "./transport";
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
  const [qr, setQR] = useState<PairingQR>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [foreground, setForeground] = useState(AppState.currentState === "active");
  const scanned = useRef(false);
  useEffect(() => {
    const subscription = AppState.addEventListener("change", state => setForeground(state === "active"));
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
      <Text style={s.body}>在电脑上打开「安全与环境」，选择「添加手机」。两台设备需接入同一局域网。</Text>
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
            </> : <>
              <Text style={s.title}>扫码配对</Text>
              <Text style={s.hint}>仅在扫码时使用相机。单次授权最多 8 小时，电脑可随时撤销。</Text>
              <Button title="打开相机" onPress={async () => {
                setError("");
                try {
                  if (!(permission?.granted || (await ask()).granted)) return setError("请在系统设置中允许使用相机。");
                  scanned.current = false;
                  scan(true);
                } catch { setError("无法打开相机。"); }
              }} />
            </>}
        {(scanning || qr) && <Button title="取消" tone="quiet" disabled={busy} onPress={() => { scan(false); setQR(undefined); }} />}
      </Panel>
      <Text style={s.hint}>预览版只操作桌面沙盒中的模拟应用。无需连接电脑也可以使用「手机助手」。</Text>
    </>}
  </>;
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
  const [busy, setBusy] = useState(false);
  const [revision, refresh] = useState(0);
  const submission = useRef({ goal: "", mode, key: "" });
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
        const { device: d } = await client.status();
        if (!valid()) return;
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
        if (submission.current.goal !== goal || submission.current.mode !== mode || !submission.current.key)
          submission.current = { goal, mode, key: transport.random(16) };
        const result = await client.submit(goal, mode, submission.current.key);
        submission.current.key = "";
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
      <Text style={s.label}>{online ? "在线" : "连接未确认"} · {session.platform} · 仅沙盒</Text>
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
          <Field multiline accessibilityLabel="任务目标" value={goal} onChangeText={setGoal} maxLength={2000} editable={!busy}
            placeholder="例如，用计算器计算 12 × 7" />
          <View style={s.row}>{(Object.keys(modes) as ExecutionMode[]).map(m =>
            <Button key={m} title={modes[m]} tone={mode === m ? "primary" : "quiet"} disabled={busy} onPress={() => setMode(m)} />)}</View>
          <Button title="提交到电脑" disabled={busy || !online || !goal.trim()} onPress={() => execute()} />
          <Text style={s.hint}>{allowed("control_task") ? "可远程控制" : "需在电脑上停止"} · {allowed("approve_action") ? "可逐次审批" : "需在电脑上审批"}</Text>
        </Panel>
        <Text style={s.title}>最近任务</Text>
        {!tasks.length && <Text style={s.hint}>这里仅显示本次配对期间从这台手机提交的任务。</Text>}
        {tasks.map(t => <Panel key={t.id}>
          <Text style={s.body} numberOfLines={2}>{t.goal}</Text>
          <Button tone="quiet" title={labels[t.status] + " · 查看详情"} onPress={() => open(t.id)} />
        </Panel>)}
      </>}
    <Button title="断开并撤销" tone="quiet" disabled={busy} onPress={async () => {
      try { await client.disconnect(); await forget(); }
      catch { Alert.alert("未确认撤销", "仅删除本机凭据后，请在电脑上撤销设备。", [
        { text: "取消" }, { text: "仅删除凭据", style: "destructive", onPress: forget },
      ]); }
    }} />
  </>;
}

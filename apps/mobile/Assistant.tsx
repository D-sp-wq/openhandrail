import { useEffect, useRef, useState } from "react";
import { Alert, Text, View } from "react-native";
import { fetch } from "expo/fetch";
import * as SecureStore from "expo-secure-store";
import { getDocumentAsync } from "expo-document-picker";
import { File, Paths } from "expo-file-system";
import { chatRequest, readReply, type Turn, type Attachment } from "../../packages/provider-sdk/chat";
import { Button, Field, Panel, styles as s, message } from "./ui";

const settingsKey = "handrail.chat.v1";
const defaults = { base: "https://api.openai.com/v1", model: "", key: "" };

async function pickFile(): Promise<Attachment | undefined> {
  const result = await getDocumentAsync({ type: ["text/plain", "text/markdown", "image/png", "image/jpeg"],
    copyToCacheDirectory: true });
  if (result.canceled) return;
  const asset = result.assets[0];
  const file = new File(asset.uri);
  try {
    const image = ["image/png", "image/jpeg"].includes(asset.mimeType ?? "");
    if (!image && !["text/plain", "text/markdown"].includes(asset.mimeType ?? ""))
      throw new Error("请选择 TXT、Markdown、PNG 或 JPEG。");
    if (!file.size || file.size > (image ? 2 * 1024 * 1024 : 32768))
      throw new Error("图片上限 2 MiB，文本上限 32 KiB，不支持空文件。");
    return image ? { name: asset.name, image: "data:" + asset.mimeType + ";base64," + await file.base64() }
      : { name: asset.name, text: await file.text() };
  } finally {
    if (file.uri.startsWith(Paths.cache.uri.replace(/\/+$/, "") + "/") && file.exists) file.delete();
  }
}

export function Assistant() {
  const [config, configure] = useState(defaults);
  const [settings, showSettings] = useState(true);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [prompt, setPrompt] = useState("");
  const [file, setFile] = useState<Attachment>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const abort = useRef<AbortController | null>(null);

  useEffect(() => {
    void SecureStore.getItemAsync(settingsKey).then(raw => {
      if (raw) { configure(JSON.parse(raw)); showSettings(false); }
    }).catch(() => setError("无法读取安全存储。")).finally(() => setReady(true));
    return () => abort.current?.abort();
  }, []);

  async function save() {
    try {
      chatRequest(config.base, config.model, "test", []);
      await SecureStore.setItemAsync(settingsKey, JSON.stringify(config), { keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY });
      showSettings(false);
      setError("");
    } catch (e) { setError(message(e)); }
  }

  async function clear() {
    setTurns([]); setFile(undefined); setPrompt(""); setError("");
    configure(defaults); showSettings(true);
    try { await SecureStore.deleteItemAsync(settingsKey); }
    catch { setError("安全存储删除失败，请重试。"); }
  }

  async function send() {
    const controller = new AbortController();
    abort.current = controller;
    setBusy(true);
    setError("");
    const timer = setTimeout(() => controller.abort(), 60000);
    try {
      const { endpoint, body } = chatRequest(config.base, config.model, prompt, turns, file);
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (config.key) headers.Authorization = "Bearer " + config.key;
      const result = await fetch(endpoint, { method: "POST", headers, body, redirect: "error", signal: controller.signal });
      if (!result.ok) return setError("模型请求失败（HTTP " + result.status + "），请检查服务、密钥和模型能力。");
      const content = readReply(await result.json());
      if (controller.signal.aborted) return;
      setTurns([...turns.slice(-18), { role: "user", content: prompt }, { role: "assistant", content }]);
      setPrompt(""); setFile(undefined);
    } catch {
      setError(controller.signal.aborted ? "已取消或超时。已发送的数据无法撤回。" : "请求失败。请检查网络和模型响应格式。");
    } finally {
      clearTimeout(timer);
      abort.current = null;
      setBusy(false);
    }
  }

  if (!ready) return <Text style={s.hint}>正在读取设置…</Text>;
  return <>
    <Text style={s.heading}>手机助手</Text>
    <Text style={s.hint}>手机直接请求你选择的模型服务，不需要连接电脑。对话只在本次会话中保留。</Text>
    {error && <Text style={s.error}>{error}</Text>}
    {settings ? <Panel>
      <Text style={s.title}>OpenAI 兼容服务</Text>
      <Text style={s.hint}>服务地址 · HTTPS</Text>
      <Field accessibilityLabel="服务地址" keyboardType="url" value={config.base}
        onChangeText={base => { configure({ ...config, base, key: "" }); setTurns([]); }} />
      <Field accessibilityLabel="模型" placeholder="模型 ID" value={config.model}
        onChangeText={model => { configure({ ...config, model }); setTurns([]); }} />
      <Field accessibilityLabel="密钥" secureTextEntry placeholder="API Key（按服务需要填写）" value={config.key}
        onChangeText={key => { configure({ ...config, key }); setTurns([]); }} />
      <Text style={s.hint}>设置和密钥保存在设备安全存储中。更换服务地址会清空密钥，更改配置会清空对话。</Text>
      <Button title="保存到本机" onPress={save} />
    </Panel> : <>
      <Button tone="quiet" title={"模型设置 · " + config.model} disabled={busy} onPress={() => showSettings(true)} />
      {turns.map((turn, i) => <View key={i} style={s.divider}>
        <Text style={s.label}>{turn.role === "user" ? "你" : config.model}</Text>
        <Text selectable style={s.body}>{turn.content}</Text>
      </View>)}
      <Panel>
        <Field accessibilityLabel="提问" placeholder="输入问题，或使用键盘听写…" multiline editable={!busy}
          maxLength={4000} value={prompt} onChangeText={setPrompt} />
        {file && <Text style={s.body}>{file.name}</Text>}
        <Button title={file ? "移除附件" : "选择图片或文本文件"} disabled={busy} tone="quiet" onPress={async () => {
          setError("");
          if (file) return setFile(undefined);
          try { setFile(await pickFile()); } catch (e) { setError(message(e)); }
        }} />
        <Text style={s.hint}>将发送问题、最近 4 轮对话与本次附件到 {config.base}。图片需要支持视觉的模型。</Text>
        {busy ? <Button tone="danger" title="停止等待" onPress={() => abort.current?.abort()} /> :
          <Button title="确认发送" disabled={!prompt.trim()} onPress={() => file ?
            Alert.alert("确认分享附件", file.name + " 将发送至 " + config.base,
              [{ text: "取消" }, { text: "发送", onPress: send }]) : send()} />}
      </Panel>
      <Button title="清空对话" tone="quiet" disabled={busy} onPress={() => { setTurns([]); setFile(undefined); setPrompt(""); }} />
    </>}
    <Button title="清除手机助手数据和密钥" tone="quiet" disabled={busy} onPress={clear} />
  </>;
}

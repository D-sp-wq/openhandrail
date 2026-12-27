import { useEffect, useState } from "react";
import { Image, Modal, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import type { mobileClient } from "../../packages/mobile-api-client";
import type { DesktopFrame } from "../../packages/shared-contracts/mobile";
import { Button, Panel, message, styles as s } from "./ui";

export function LiveDesktop({ client }: { client: ReturnType<typeof mobileClient> }) {
  const [running, run] = useState(false);
  const [frame, show] = useState<DesktopFrame>();
  const [wide, expand] = useState(false);
  const [error, report] = useState("");
  useEffect(() => {
    if (!running) { show(undefined); expand(false); return; }
    let cancelled = false;
    let key = "";
    let timer: ReturnType<typeof setTimeout>;
    const close = () => { if (key) void client.closeStream(key).catch(() => {}); };
    async function watch() {
      try {
        const start = await client.openStream();
        key = start.stream;
        if (cancelled) { close(); return; }
        let seq = 0;
        async function next() {
          try {
            const data = await client.frame(key, seq);
            if (cancelled) return;
            if (data.jpeg && data.height && data.width && data.seq > seq) {
              seq = data.seq;
              show(data);
            }
            timer = setTimeout(next, Math.max(350, start.interval_ms));
          } catch (e) { if (!cancelled) { report(message(e)); run(false); } }
        }
        await next();
      } catch (e) { if (!cancelled) { report(message(e)); run(false); } }
    }
    void watch();
    return () => { cancelled = true; clearTimeout(timer); close(); };
  }, [client, running]);
  const picture = (full: boolean) => frame?.jpeg && frame.width && frame.height ?
    <Image accessibilityLabel="实时主屏画面" source={{ uri: "data:image/jpeg;base64," + frame.jpeg }}
      fadeDuration={0} resizeMode="contain" style={full ? { flex: 1, width: "100%" } :
        { width: "100%", aspectRatio: frame.width / frame.height, maxHeight: 380 }} /> : null;
  const stop = <Button title="停止共享" tone="danger" onPress={() => run(false)} />;
  return <Panel>
    <Text style={s.title}>主屏幕直播</Text>
    {error && <Text style={s.error}>{error}</Text>}
    {!running ? <>
      <Text style={s.hint}>共享整个主屏幕，包含通知和其他应用。需电脑端确认，最长 5 分钟，切到后台停止。</Text>
      <Button title="请求共享主屏幕" onPress={() => { report(""); run(true); }} />
    </> : <>
      {!frame ? <Text style={s.body}>等待电脑端确认…</Text> :
        <Text style={s.label}>正在共享 · {frame.width} × {frame.height} · 第 {frame.seq} 帧</Text>}
      {!wide && picture(false)}
      <View style={s.row}>
        {stop}
        {frame && <Button tone="quiet" title="全屏查看" onPress={() => expand(true)} />}
      </View>
      <Modal visible={wide} onRequestClose={() => expand(false)} supportedOrientations={["portrait","landscape"]}>
        <SafeAreaView style={{ flex: 1, backgroundColor: "#102025", padding: 8 }}>
          {wide && picture(true)}
          <View style={s.row}>{stop}<Button title="返回任务" tone="quiet" onPress={() => expand(false)} /></View>
        </SafeAreaView>
      </Modal>
    </>}
  </Panel>;
}

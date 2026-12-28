import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { microphoneError, speechLevel, startRecording } from "../voice";
import { Button } from "./Button";

interface Props {
  deviceId: string;
  onChange: (deviceId: string) => void;
  running: boolean;
  level: number;
}

export function MicrophoneControls({ deviceId, onChange, running, level }: Props) {
  const [inputs, setInputs] = useState<MediaDeviceInfo[]>([]);
  const [hint, setHint] = useState("");
  const [testing, setTesting] = useState(false);
  const [testLevel, setTestLevel] = useState(0);
  const test = useRef<AbortController | null>(null);

  // Labels may be unavailable until the user grants access. Enumeration does
  // not open a stream. Never silently substitute a newly connected device.
  useEffect(() => {
    const devices = navigator.mediaDevices;
    if (!devices?.enumerateDevices) return;
    let revision = 0;
    async function refresh() {
      const request = ++revision;
      try {
        const list = await devices.enumerateDevices();
        if (request === revision) {
          setInputs(list.filter(d => d.kind === "audioinput" && d.deviceId && d.deviceId !== "default"));
        }
      } catch {
        // Keep the system default and the last selection if listing is blocked.
      }
    }
    void refresh();
    devices.addEventListener("devicechange", refresh);
    return () => {
      revision++;
      devices.removeEventListener("devicechange", refresh);
    };
  }, [running, testing]);

  function stop(message = "") {
    test.current?.abort();
    test.current = null;
    setTesting(false);
    setTestLevel(0);
    setHint(message);
  }

  useLayoutEffect(() => {
    stop();
    const leave = () => stop();
    const hide = () => { if (document.hidden) stop(); };
    window.addEventListener("blur", leave);
    window.addEventListener("pagehide", leave);
    document.addEventListener("visibilitychange", hide);
    return () => {
      test.current?.abort();
      test.current = null;
      window.removeEventListener("blur", leave);
      window.removeEventListener("pagehide", leave);
      document.removeEventListener("visibilitychange", hide);
    };
  }, [deviceId, running]);

  async function check() {
    if (running || test.current || document.hidden) return;
    const controller = test.current = new AbortController();
    const { signal } = controller;
    setTesting(true);
    setHint("正在开启麦克风…");
    let received = false;
    let timer = window.setTimeout(() => stop("开启超时，请检查麦克风权限。"), 30000);
    signal.addEventListener("abort", () => window.clearTimeout(timer), { once: true });
    try {
      // Discard every frame immediately. No transcript or recording is created.
      await startRecording(signal, () => stop("麦克风已断开，请重新选择设备。"), () => {}, {
        deviceId, onLevel: value => {
          if (value >= speechLevel) received = true;
          setTestLevel(value);
        },
      });
      if (signal.aborted) return;
      window.clearTimeout(timer);
      setHint("请说话，5 秒后自动停止。仅测音量，不转写或保存。");
      timer = window.setTimeout(() => stop(received
        ? "检测完成，已收到声音。"
        : "检测完成，未收到明显声音。请检查静音和输入音量。"), 5000);
    } catch (error) {
      if (!signal.aborted) stop(microphoneError(error));
    }
  }

  return <div className="my-1.5 space-y-1">
    {!running && <div className="flex items-center gap-2">
      <select aria-label="输入麦克风" disabled={testing} value={deviceId}
        className="focus-ring min-w-0 flex-1 rounded-lg bg-white px-2 py-1.5"
        onChange={event => onChange(event.target.value)}>
        <option value="">系统默认麦克风</option>
        {deviceId && !inputs.some(d => d.deviceId === deviceId) &&
          <option value={deviceId} disabled>所选设备不可用</option>}
        {inputs.map((input, index) => <option value={input.deviceId} key={input.deviceId}>
          {input.label || "麦克风 " + (index + 1)}
        </option>)}
      </select>
      <Button size="sm" variant={testing ? "danger" : "secondary"} onClick={() => testing ? stop() : void check()}>
        {testing ? "停止测试" : "测试麦克风"}
      </Button>
    </div>}
    {(testing || running) && <div className="flex items-center gap-2">
      输入电平
      <meter className="min-w-0 flex-1" aria-label="麦克风电平" min={0} max={100} value={running ? level : testLevel} />
    </div>}
    {!running && hint && <p role="status">{hint}</p>}
  </div>;
}

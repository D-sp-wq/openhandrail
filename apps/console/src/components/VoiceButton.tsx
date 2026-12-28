import { useCallback, useEffect, useEffectEvent, useId, useRef, useState } from "react";
import { Mic } from "lucide-react";
import { api, ApiError } from "../api";
import type { VoiceInfo } from "../types";
import { startRecording } from "../voice";
import { Button } from "./Button";

interface Session {
  trigger: number | string;
  controller: AbortController;
  interrupted: boolean;
  timer?: number;
  stop?: () => Blob;
  transcribing?: boolean;
}

export function VoiceButton({ voice, busy, onActive, onText, onInterrupt }: {
  voice?: VoiceInfo;
  busy: boolean;
  onActive: (active: boolean) => void;
  onText: (text: string, interrupted: boolean) => boolean;
  onInterrupt?: () => void;
}) {
  const current = useRef<Session | null>(null);
  const [phase, setPhase] = useState<"idle" | "opening" | "recording" | "transcribing">("idle");
  const [hint, setHint] = useState("");
  const hintId = useId();
  const ready = voice?.state === "ready";
  const streaming = ready && voice?.streaming === true;
  const recording = phase === "recording";
  const talkEnabled = window.handrailWindow?.talkEnabled;

  const finish = useCallback((note: string) => {
    const session = current.current;
    if (!session) return;
    current.current = null;
    window.clearTimeout(session.timer);
    session.controller.abort();
    onActive(false);
    setPhase("idle");
    setHint(note);
  }, [onActive]);

  useEffect(() => {
    const cancel = () => finish("已取消语音输入。");
    const hide = () => { if (document.hidden) cancel(); };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && current.current) {
        event.preventDefault();
        event.stopImmediatePropagation();
        cancel();
      }
    };
    window.addEventListener("keydown", escape, true);
    window.addEventListener("blur", cancel);
    window.addEventListener("pagehide", cancel);
    document.addEventListener("visibilitychange", hide);
    return () => {
      window.removeEventListener("keydown", escape, true);
      window.removeEventListener("blur", cancel);
      window.removeEventListener("pagehide", cancel);
      document.removeEventListener("visibilitychange", hide);
      cancel();
    };
  }, [finish]);

  useEffect(() => {
    if (!ready || busy) finish("已取消语音输入。");
  }, [ready, busy, finish]);

  async function release(trigger: Session["trigger"]) {
    const session = current.current;
    if (!session || session.trigger !== trigger || session.transcribing) return;
    if (!session.stop) return finish("尚未开始录音，请授权后再按住说话。");
    session.transcribing = true;
    window.clearTimeout(session.timer);
    const audio = session.stop();
    if (!audio.size) return finish("录音太短，请按住说话。");
    setPhase("transcribing");
    setHint(streaming ? "正在本机识别，边说边显示；按 Esc 取消。" : "正在本机识别，按 Esc 取消。");
    session.timer = window.setTimeout(() => finish("本地识别超时，请重试。"), 25000);
    try {
      let text: string;
      if (streaming) {
        const last = await api.streamTranscribe(audio, session.controller.signal, frame => {
          if (session !== current.current || frame.final) return;
          setHint(`识别中：${frame.text || "…"}`);
        });
        text = last.text;
      } else {
        text = (await api.transcribe(audio, session.controller.signal)).text;
      }
      if (session !== current.current) return;
      if (!text.trim()) return finish("未识别到语音，请重试。");
      if (session.interrupted && /^(?:停|停止|停一下|stop)[。.!！,，?？]*$/i.test(text.replace(/\s/g, ""))) {
        return finish("已请求停止，草稿未变。");
      }
      if (!onText(text, session.interrupted)) return finish("追加后将超过 2000 字符，已保留原草稿。请缩短后重试。");
      finish("已追加到草稿，提交前请核对。");
    } catch (error) {
      if (session === current.current) finish(error instanceof ApiError ? error.message : "识别失败，请重试。");
    }
  }

  async function begin(trigger: Session["trigger"]) {
    if (!ready || busy || current.current) return;
    const session: Session = { trigger, controller: new AbortController(), interrupted: !!onInterrupt };
    current.current = session;
    onActive(true);
    // Stop on key-down, even if microphone permission or transcription later fails.
    onInterrupt?.();
    setPhase("opening");
    setHint("正在开启麦克风，请保持按住。");
    const failed = () => {
      if (session === current.current) finish("无法录音，请检查浏览器支持和麦克风权限，或改用文字输入。");
    };
    session.timer = window.setTimeout(() => { if (session === current.current) finish("开启麦克风超时，请检查浏览器权限提示。"); }, 30000);
    try {
      session.stop = await startRecording(session.controller.signal, failed);
      if (session !== current.current) return;
      window.clearTimeout(session.timer);
      session.timer = window.setTimeout(() => void release(trigger), 30000);
      setPhase("recording");
      setHint("松开或满 30 秒后识别，按 Esc 取消。");
    } catch (error) {
      if (session !== current.current) return;
      const code = error instanceof Error || error instanceof DOMException ? error.name : "";
      const hints: Record<string, string> = {
        NotAllowedError: "麦克风访问被拒绝（NotAllowedError）。检查站点权限；若内置浏览器未弹窗，请在独立 Edge 或 Chrome 中打开此地址。",
        NotFoundError: "找不到麦克风（NotFoundError）。请在 Windows 声音设置中检查输入设备。",
        NotReadableError: "无法读取麦克风（NotReadableError）。请检查设备是否被占用或已断开。",
        SecurityError: "当前浏览环境限制了麦克风访问，请使用独立浏览器。",
        NotSupportedError: "当前浏览器不支持所需音频格式，请换用 Edge 或 Chrome。",
      };
      if (!navigator.mediaDevices?.getUserMedia) finish("此浏览器未提供麦克风接口。请在独立 Edge 或 Chrome 中打开当前地址。");
      else if (typeof AudioContext === "undefined" || typeof AudioWorkletNode === "undefined") finish("此浏览器不支持录音处理组件，请换用独立浏览器。");
      else finish(hints[code] ?? "录音组件启动失败（" + (code || "未知错误") + "），请刷新页面或换用独立浏览器。");
    }
  }

  const onTalk = useEffectEvent((down: boolean) => {
    if (!down) void release("desktop");
    else if (!document.hidden && document.hasFocus()) void begin("desktop");
  });
  useEffect(() => {
    if (talkEnabled) return window.handrailWindow?.onTalk(onTalk);
  }, [talkEnabled]);

  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5">
      <Button
        variant={recording ? "dangerSolid" : "secondary"}
        className="touch-none select-none"
        aria-label={!ready ? "离线语音输入" : onInterrupt ? "按住打断改口" : "按住说话，离线语音输入"}
        aria-describedby={hintId}
        disabled={!ready || busy || phase === "transcribing"}
        onContextMenu={event => event.preventDefault()}
        onPointerDown={event => {
          if (event.button !== 0 || !event.isPrimary) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          void begin(event.pointerId);
        }}
        onPointerUp={event => void release(event.pointerId)}
        onLostPointerCapture={event => {
          if (current.current?.trigger === event.pointerId && !current.current.transcribing) finish("已取消录音。");
        }}
        onPointerCancel={() => finish("已取消录音。")}
        onKeyDown={event => {
          if (event.key !== " " && event.key !== "Enter") return;
          event.preventDefault();
          if (!event.repeat) void begin(event.key);
        }}
        onKeyUp={event => void release(event.key)}
        onBlur={() => {
          if (typeof current.current?.trigger === "string" && !current.current.transcribing) finish("已取消录音。");
        }}
      >
        <Mic className="size-4" aria-hidden="true" />
        {recording ? "录音中" : phase === "transcribing" ? "识别中…" : onInterrupt ? "按住打断改口" : "按住说话"}
      </Button>
      <span id={hintId} role="status" className="min-w-0 flex-1 basis-48 text-xs leading-5 text-ink-600">
        {ready
          ? phase === "idle" && onInterrupt
            ? `按下${talkEnabled ? "按钮或 Ctrl+Alt+V " : "按钮"}即请求停止，松开后核对新草稿。`
            : hint
          : voice?.hint ?? ""}
      </span>
    </div>
  );
}

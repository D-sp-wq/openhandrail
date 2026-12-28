import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from "react";
import { AudioLines, Square } from "lucide-react";
import { api, ApiError } from "../api";
import { isActive, statusDetail } from "../format";
import type { ProviderInfo, Task } from "../types";
import { createPhraseDetector, startRecording } from "../voice";
import { Button } from "./Button";

type Turn = { role: "user" | "assistant"; text: string };
type Phase = "ready" | "opening" | "listening" | "hearing" | "transcribing" | "thinking" | "reading" | "settling";
const labels: Record<Phase, string> = {
  ready: "语音对话", opening: "开启麦克风…", listening: "正在听", hearing: "说话中",
  transcribing: "本机识别中", thinking: "等待回答，可直接说话打断", reading: "本机播报中，暂不收音",
  settling: "播报结束，准备收音…",
};

async function dialogue(provider: ProviderInfo, turns: Turn[], signal: AbortSignal) {
  const response = await fetch("/api/v1/voice/dialogue", {
    method: "POST", headers: { "Content-Type": "application/json" }, signal, redirect: "error",
    body: JSON.stringify({ provider_id: provider.id, revision: provider.config.revision, turns }),
  });
  const data = await response.json();
  if (!response.ok || typeof data?.reply !== "string" || !data.reply.trim() || data.reply.length > 600) {
    throw new Error("对话服务不可用");
  }
  return data.reply.trim() as string;
}

function localVoice(language: string) {
  if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) return;
  return window.speechSynthesis.getVoices().find(voice =>
    voice.localService && voice.lang.split(/[-_]/)[0] === language.split(/[-_]/)[0]);
}

interface Props {
  language: string;
  providers: ProviderInfo[];
  task: Task | null;
  onStop: () => void;
  onDraft: (text: string, revise: boolean) => boolean;
  onClose: () => void;
}

export function VoiceDialogue({ language, providers, task, onStop, onDraft, onClose }: Props) {
  const [destination, setDestination] = useState("");
  const [consent, setConsent] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>("ready");
  const [spoken, setSpoken] = useState(false);
  const [voice, setVoice] = useState(() => localVoice(language));
  const [heard, setHeard] = useState("");
  const [answer, setAnswer] = useState("");
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const interrupt = useRef<() => void>(() => {});
  const available = providers.filter(p => p.id !== "demo" && p.config.configured &&
    Number.isInteger(p.config.revision) && p.config.model && p.config.base_url);
  const provider = available.find(p => p.id === destination);
  const key = JSON.stringify([language, destination, provider?.config.revision, provider?.config.model, provider?.config.base_url]);
  const running = consent !== null;

  useEffect(() => {
    const update = () => setVoice(localVoice(language));
    const synth = window.speechSynthesis;
    synth?.addEventListener("voiceschanged", update);
    return () => synth?.removeEventListener("voiceschanged", update);
  }, [language]);

  const close = useEffectEvent(onClose);
  const local = useEffectEvent((text: string) => {
    const command = text.replace(/\s/g, "").replace(/[。.!！,，?？]+$/, "").toLowerCase();
    if (/^(结束对话|退出对话|关闭麦克风|stoplistening)$/.test(command)) {
      onClose();
      return "";
    }
    if (/^(停|停止|停一下|停止任务|取消任务|stop|stoptask)$/.test(command)) {
      if (!task || !isActive(task.status)) return "当前没有正在执行的任务。";
      onStop();
      return "已请求停止，请核对已执行的操作。";
    }
    if (/^(?:当前|现在)?(?:任务)?(?:进度|进度如何|状态|到哪了|到哪一步了|做到哪了|怎么样了|刚才做了什么|status|progress)$/.test(command)) {
      if (!task) return "当前没有任务。";
      const last = task.plan[task.current_step - 1];
      return `${statusDetail(task.status, task.verification)}，已执行 ${task.current_step} 步。` +
        (last ? `上一步是${last.title}，${last.verification === "verified" ? "已验证" : "结果未验证"}。` : "") +
        (task.pending_approval ? "请先结束对话，再核对审批卡。" : "");
    }
    if (/^(批准|同意|确认|执行|允许|approve|confirm)$/.test(command)) return "语音不能代替审批或提交任务。";
    const correction = /^(?:改\s*成|改\s*为|换\s*成|改\s*口)[，,：:\s]*(.+)$/u.exec(text);
    if (correction && task?.mode === "act" && isActive(task.status)) {
      onStop();
      return onDraft(correction[1], true) ? "已请求停止并追加改口草稿，请核对。" : "已请求停止。草稿过长，请手动修改。";
    }
    if (destination) return null;
    if (task && isActive(task.status)) return "任务进行中。可问进度，或说「停止任务」「改成」加上新目标。";
    return onDraft(text, false) ? "已追加到草稿。结束对话后请核对再提交。" : "草稿过长，请手动修改。";
  });

  useEffect(() => {
    const hide = () => { if (document.hidden) close(); };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.repeat || event.isComposing) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      close();
    };
    const leave = () => close();
    document.addEventListener("visibilitychange", hide);
    window.addEventListener("blur", leave);
    window.addEventListener("pagehide", leave);
    window.addEventListener("keydown", escape, true);
    return () => {
      document.removeEventListener("visibilitychange", hide);
      window.removeEventListener("blur", leave);
      window.removeEventListener("pagehide", leave);
      window.removeEventListener("keydown", escape, true);
    };
  }, []);

  // Revoke the old destination before any new recording or response can run.
  useLayoutEffect(() => {
    if (destination && !provider) setDestination("");
    if (!running) return;
    if (consent !== key || document.hidden) {
      setConsent(null);
      setDraft("");
      setAnswer("");
      setHeard("");
      setPhase("ready");
      setNote("配置已变更，对话已结束。请重新核对。");
      return;
    }
    const mic = new AbortController();
    let operation: AbortController | undefined;
    let history: Turn[] = [];
    let muted = true;
    let reading: SpeechSynthesisUtterance | undefined;
    let timer: number;
    const fail = (message: string) => {
      if (mic.signal.aborted) return;
      mic.abort();
      setConsent(null);
      setPhase("ready");
      setNote(message);
    };
    function listen() {
      if (mic.signal.aborted) return;
      window.clearTimeout(timer);
      muted = false;
      setPhase("listening");
      timer = window.setTimeout(() => fail("静音超过 60 秒，麦克风已关闭。"), 60000);
    }
    function finishSpeech() {
      // Output can still be buffered by the device after a cancellation.
      window.clearTimeout(timer);
      muted = true;
      detector.reset();
      setPhase("settling");
      timer = window.setTimeout(listen, 240);
    }
    function cancel() {
      operation?.abort();
      if (reading) {
        reading = undefined;
        window.speechSynthesis.cancel();
        return finishSpeech();
      }
      detector.reset();
      listen();
    }
    interrupt.current = cancel;
    function respond(reply: string) {
      if (mic.signal.aborted || !reply) return;
      setAnswer(reply);
      const local = spoken && localVoice(language);
      if (!local) return listen();
      muted = true;
      detector.reset();
      setPhase("reading");
      const line = reading = new SpeechSynthesisUtterance(reply);
      line.voice = local;
      line.lang = local.lang;
      line.onend = line.onerror = () => {
        if (reading !== line || mic.signal.aborted) return;
        reading = undefined;
        finishSpeech();
      };
      timer = window.setTimeout(cancel, 45000);
      window.speechSynthesis.speak(line);
    }
    async function process(audio: Blob) {
      window.clearTimeout(timer);
      muted = true;
      setPhase("transcribing");
      const request = operation = new AbortController();
      const signal = AbortSignal.any([mic.signal, request.signal, AbortSignal.timeout(45000)]);
      try {
        const { text } = await api.transcribe(audio, signal);
        signal.throwIfAborted();
        if (document.hidden) return;
        if (!text.trim()) return listen();
        setHeard(text);
        setAnswer("");
        setDraft("");
        const result = local(text.trim());
        if (result !== null) return respond(result);
        if (!provider || text.length > 1000) return respond("这句话未发送，请缩短后重试。");
        setPhase("thinking");
        muted = false;
        const turns: Turn[] = [...history, { role: "user", text }];
        const reply = await dialogue(provider, turns, signal);
        signal.throwIfAborted();
        if (document.hidden) return;
        history = [...turns, { role: "assistant" as const, text: reply }].slice(-6);
        setDraft(reply);
        respond(reply);
      } catch (error) {
        if (mic.signal.aborted || request.signal.aborted) return;
        if (error instanceof ApiError && error.code === "VOICE_NO_SPEECH") return listen();
        fail(error instanceof ApiError ? error.message : "对话中断，请核对模型或本机语音配置后重试。");
      }
    }
    const detector = createPhraseDetector(() => {
      window.clearTimeout(timer);
      // AudioWorklet may stop sending frames if the device gets suspended.
      timer = window.setTimeout(() => fail("收音中断，麦克风已关闭。"), 35000);
      operation?.abort();
      setPhase("hearing");
    }, audio => void process(audio));
    const failed = () => fail("无法录音，请检查麦克风权限后重新开启。");
    timer = window.setTimeout(failed, 30000);
    void startRecording(mic.signal, failed, frame => {
      if (!muted && !mic.signal.aborted && !document.hidden) detector.push(frame);
    }).then(listen, failed);
    return () => {
      window.clearTimeout(timer);
      mic.abort();
      operation?.abort();
      interrupt.current = () => {};
      if (reading) window.speechSynthesis.cancel();
    };
    // A refresh with identical settings must not reopen the microphone.
  }, [consent, key]);

  return (
    <section aria-label="语音对话" className="mt-2 rounded-xl bg-rail-50 px-3 py-2 text-xs leading-5 text-rail-900">
      <div className="flex items-center gap-2">
        <AudioLines aria-hidden className="size-4 shrink-0" />
        <strong role="status" className="mr-auto">{labels[phase]}</strong>
        {(phase === "reading" || phase === "thinking") &&
          <Button size="sm" variant="secondary" onClick={() => interrupt.current()}>打断回答</Button>}
        <Button size="sm" variant={running ? "danger" : "ghost"} onClick={onClose}>
          {running && <Square aria-hidden className="size-3 fill-current" />}{running ? "结束对话" : "返回"}
        </Button>
      </div>
      {!running ? <>
        <p>本机分句识别。可说「进度如何」「停止任务」或「改成…」。语音不会批准或提交任务。</p>
        <div className="my-1.5 flex flex-wrap items-center gap-3">
          <select aria-label="对话模型" value={destination} onChange={e => setDestination(e.target.value)}
            className="focus-ring max-w-64 rounded-lg bg-white px-2 py-1.5">
            <option value="">仅本机 · 查询和填草稿</option>
            {available.map(p => <option key={p.id} value={p.id}>{p.display_name} · {p.config.model}</option>)}
          </select>
          {voice && <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={spoken} onChange={e => setSpoken(e.target.checked)} />本机播报
          </label>}
        </div>
        {provider && <div className="mb-2 break-words rounded-lg bg-signal-50 px-2 py-1 text-signal-700">
          <p>{provider.config.model} · <bdi className="break-all">{provider.config.base_url}</bdi></p>
          每句识别文字和最近三轮对话会发送给此模型，可能离开本机。录音仅在本机识别。
        </div>}
        <Button size="sm" variant={provider ? "amber" : "primary"} disabled={!!destination && !provider}
          onClick={() => {
            setHeard(""); setAnswer(""); setNote(""); setDraft("");
            setPhase("opening"); setConsent(key);
          }}>{destination ? "允许本次对话发送文字并开启麦克风" : "开启麦克风"}</Button>
      </> : <p className="break-words">静音 60 秒或离开胶囊会结束。Esc 退出。{provider ? `文字发往 ${provider.config.model}` : "仅本机识别"}</p>}
      {note && <p role="alert" className="text-danger-700">{note}</p>}
      {(heard || answer) && <div className="mt-2 max-h-32 overflow-auto break-words rounded-lg bg-white px-2 py-1">
        <p className="text-ink-500">{heard}</p>
        {answer && <p aria-live="polite">{answer}</p>}
      </div>}
      {draft && !task?.input_stopping && !(task && isActive(task.status)) &&
        <Button size="sm" variant="secondary" className="mt-2" onClick={() => {
          if (onDraft(draft, false)) onClose();
          else setNote("草稿过长，请手动修改。");
        }}>追加回答到草稿</Button>}
    </section>
  );
}

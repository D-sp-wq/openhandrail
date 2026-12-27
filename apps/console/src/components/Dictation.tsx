import { useEffect, useRef, useState } from "react";
import { Mic, Square } from "lucide-react";
import { Button } from "./Button";

interface Recognizer {
  processLocally?: boolean;
  lang: string;
  continuous: boolean;
  start(): void;
  abort(): void;
  onresult: (event: { results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void;
  onerror: () => void;
  onend: () => void;
}

type SpeechWindow = Window & {
  SpeechRecognition?: new () => Recognizer;
  webkitSpeechRecognition?: new () => Recognizer;
};

export function Dictation({ onText, onListen, busy }: {
  onText: (text: string) => void; onListen: (active: boolean) => void; busy: boolean;
}) {
  const current = useRef<Recognizer | null>(null);
  const [active, setActive] = useState(false);
  const [hint, setHint] = useState("听写内容只填入草稿，提交前请核对。");
  useEffect(() => {
    function cancel() {
      const previous = current.current;
      current.current = null;
      previous?.abort();
    }
    function hide() {
      if (document.hidden && current.current) {
        cancel();
        setActive(false);
        onListen(false);
      }
    }
    document.addEventListener("visibilitychange", hide);
    return () => { document.removeEventListener("visibilitychange", hide); cancel(); };
  }, [onListen]);

  function toggle() {
    if (current.current) {
      const previous = current.current;
      current.current = null;
      previous.abort();
      setActive(false);
      onListen(false);
      setHint("已取消本次听写。");
      return;
    }
    const browser = window as SpeechWindow;
    const Recognition = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
    const unsupported = "需要支持本地听写的浏览器和已安装的中文语音包。未启用云端识别。";
    if (!Recognition) return setHint(unsupported);
    try {
      const speech = new Recognition();
      if (!("processLocally" in speech)) return setHint(unsupported);
      speech.processLocally = true;
      if (!speech.processLocally) return setHint(unsupported);
      speech.lang = "zh-CN";
      speech.continuous = false;
      current.current = speech;
      function finish(note: string) {
        if (current.current !== speech) return;
        current.current = null;
        setHint(note);
        setActive(false);
        onListen(false);
      }
      speech.onresult = event => {
        if (current.current !== speech) return;
        const result = event.results[0];
        if (result?.isFinal && result[0].transcript.trim()) {
          onText(result[0].transcript);
          finish("已填入草稿，请核对后再提交。");
        }
      };
      speech.onerror = () => finish("听写失败，请检查麦克风权限和本地中文语音包。");
      speech.onend = () => finish("没有识别到语音，请重试。");
      setActive(true);
      onListen(true);
      setHint("正在本地识别，请说出任务目标…");
      speech.start();
    } catch {
      current.current = null;
      setActive(false);
      onListen(false);
      setHint(unsupported);
    }
  }

  return <div className="mt-2 flex flex-wrap items-center gap-3">
    <Button size="sm" variant={active ? "danger" : "secondary"} disabled={busy} onClick={toggle}>
      {active ? <Square className="size-4" /> : <Mic className="size-4" />}
      {active ? "取消听写" : "本地听写"}
    </Button>
    <span role="status" className="text-xs text-ink-600">{hint}</span>
  </div>;
}

import type { Phase } from "../core/overlayState";

const poses = {
  idle: "sitting", prompt: "listen", thinking: "think", working: "work", guiding: "point",
  paused: "pause", confirm: "ask", done: "happy", failed: "confused", stopped: "rest",
} as const satisfies Record<Phase, string>;

export type Pose = (typeof poses)[Phase] | "sleep" | "wake" | "drag" | "pet";
export const poseFor = ({ phase }: { phase: Phase }): Pose => poses[phase];
export const NAP_MS = 60_000;

/** Transient idle gestures never obscure a task that needs attention. */
export function companion(button: HTMLElement) {
  let phase: Phase = "idle";
  let pose: Pose = "sitting";
  let timer: ReturnType<typeof setTimeout> | undefined;
  let visible = true;
  function paint(next: Pose, delay = 0, then: Pose = "sitting"): void {
    clearTimeout(timer);
    pose = next;
    button.dataset["pose"] = next;
    if (!visible || document.hidden || phase !== "idle") return;
    if (delay) timer = setTimeout(() => paint(then), delay);
    else if (next === "sitting") timer = setTimeout(() => paint("sleep"), NAP_MS);
  }
  function refresh(): void {
    button.toggleAttribute("data-suspended", !visible || document.hidden);
    paint(poseFor({ phase }));
  }
  button.addEventListener("pointerenter", () => {
    if (phase === "idle") paint(pose === "sleep" ? "wake" : "pet", 1300);
  });
  button.addEventListener("pointermove", (event) => {
    if (event.buttons === 1 && phase === "idle" && pose !== "drag") paint("drag");
  });
  for (const name of ["pointerup", "pointercancel", "lostpointercapture", "pointerleave"]) {
    button.addEventListener(name, () => { if (pose === "drag") paint("sitting"); });
  }
  refresh();
  return {
    visibility(on: boolean) { visible = on; refresh(); },
    update(next: Phase) {
      if (phase === next) return;
      phase = next;
      refresh();
    },
  };
}

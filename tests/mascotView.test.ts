import { beforeEach, describe, expect, it, vi } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { createMascotView, poseFor } from "../src/ui/mascotView";

const state = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
const started: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "Export", at: 0 }];
const working: OverlayInput[] = [...started, { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false }];

describe("poseFor", () => {
  it.each([
    ["idle", initialState(), "sitting"],
    ["listening", state([{ type: "ui/open" }]), "listen"],
    ["thinking", state(started), "think"],
    ["working", state(working), "work"],
    ["paused", state([...working, { type: "paused", task: "t1", reason: "r", resumable: true }]), "pause"],
    ["asking", state([...working, { type: "confirm", task: "t1", id: "c", question: "Send?", allow: "Send" }]), "ask"],
    ["done", state([...working, { type: "done", task: "t1", summary: "ok", steps: 1 }]), "happy"],
    ["failed", state([...working, { type: "failed", task: "t1", reason: "no", detail: "" }]), "confused"],
  ] as const)("is %s → %s", (_name, s, pose) => {
    expect(poseFor(s)).toBe(pose);
  });
});

describe("createMascotView", () => {
  let root: HTMLElement;
  let calls: [string, Record<string, unknown> | undefined][];
  let frames: (() => void)[];
  let show: (state: OverlayState) => void;

  beforeEach(() => {
    document.body.innerHTML = '<div id="root"></div>';
    root = document.getElementById("root") as HTMLElement;
    calls = [];
    frames = [];
    show = createMascotView(root, { invoke: async (command, args) => void calls.push([command, args]) }, (run) => frames.push(run));
  });

  it("shows the vector dragon at work", () => {
    show(state(working));
    expect(root.querySelector(".chi-work")).not.toBeNull();
    expect(root.querySelector("button")?.dataset.pose).toBe("work");
  });

  it("returns to the confused pose after recovery", () => {
    const failed = state([...working, { type: "failed", task: "t1", reason: "no", detail: "" }]);
    show(failed);
    show(failed);
    expect(root.querySelector("button")?.dataset.pose).toBe("confused");
    show(initialState());
    show(failed);
    expect(root.querySelector("button")?.dataset.pose).toBe("confused");
  });

  it("describes what is happening for screen readers", () => {
    show(state(working));
    expect(root.querySelector("button")?.getAttribute("aria-label")).toBe("OpenHandrail: Clicking Export");
  });

  it("says it is ready when idle", () => {
    show(initialState());
    expect(root.querySelector("button")?.getAttribute("aria-label")).toBe("OpenHandrail: ready. Click to open.");
  });

  it("shows only its pose, and leaves the words to the bar", () => {
    show(state(working));
    expect(root.textContent).toBe("");
  });

  it("opens the bar when clicked", () => {
    show(initialState());
    root.querySelector("button")?.click();
    expect(calls).toEqual([["mascot_clicked", undefined]]);
  });

  const mouse = (type: string, screenX: number, screenY: number, buttons: number): void => {
    const init = { bubbles: true, cancelable: true, button: 0, buttons, detail: 1, screenX, screenY };
    const event = type === "click" ? new MouseEvent(type, init) : new PointerEvent(type, { ...init, pointerId: 1 });
    root.querySelector("svg")?.dispatchEvent(event);
  };

  it("follows the pointer when dragged, and does not open the bar on letting go", () => {
    mouse("pointerdown", 500, 500, 1);
    mouse("pointermove", 460, 480, 1);
    frames.splice(0).forEach((run) => run());
    mouse("pointerup", 450, 470, 0);
    mouse("click", 450, 470, 0);
    expect(calls).toEqual([
      ["begin_mascot_drag", undefined],
      ["drag_mascot", { dx: -40, dy: -20 }],
      ["drag_mascot", { dx: -50, dy: -30 }],
      ["end_mascot_drag", undefined],
    ]);
  });

  it("opens the bar when the hand wobbles during a click", () => {
    mouse("pointerdown", 500, 500, 1);
    mouse("pointermove", 501, 501, 1);
    mouse("pointerup", 501, 501, 0);
    mouse("click", 501, 501, 0);
    expect(calls).toEqual([["mascot_clicked", undefined]]);
  });

  it("counts a move of three pixels as a drag", () => {
    mouse("pointerdown", 500, 500, 1);
    mouse("pointermove", 503, 500, 1);
    mouse("pointerup", 503, 500, 0);
    mouse("click", 503, 500, 0);
    expect(calls.map(([name]) => name)).toEqual(["begin_mascot_drag", "drag_mascot", "end_mascot_drag"]);
  });

  it("does not open the bar when dragged away and put back", () => {
    mouse("pointerdown", 500, 500, 1);
    mouse("pointermove", 400, 400, 1);
    mouse("pointermove", 500, 500, 1);
    mouse("pointerup", 500, 500, 0);
    mouse("click", 500, 500, 0);
    expect(calls.map(([name]) => name)).not.toContain("mascot_clicked");
    mouse("pointerdown", 500, 500, 1);
    mouse("pointerup", 500, 500, 0);
    mouse("click", 500, 500, 0);
    expect(calls.at(-1)).toEqual(["mascot_clicked", undefined]);
  });

  it("still opens the bar from the keyboard after a drag", () => {
    mouse("pointerdown", 500, 500, 1);
    mouse("pointermove", 460, 480, 1);
    mouse("pointerup", 460, 480, 0);
    root.querySelector("button")?.click();
    expect(calls.at(-1)).toEqual(["mascot_clicked", undefined]);
  });

  it("opens its own menu on a right click, in place of the web page's", () => {
    const event = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
    root.querySelector("svg")?.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    expect(calls).toEqual([["mascot_menu", undefined]]);
  });
});

it("sleeps only when idle, wakes on touch and never sleeps through confirmation", () => {
  vi.useFakeTimers();
  try {
    const root = document.createElement("div");
    const show = createMascotView(root, { invoke: async () => {} }, () => {});
    const pet = root.querySelector("button")!;
    show(initialState());
    vi.advanceTimersByTime(60001);
    expect(pet.dataset.pose).toBe("sleep");
    pet.dispatchEvent(new Event("pointerenter"));
    expect(pet.dataset.pose).toBe("wake");
    show(state([...working, { type: "confirm", task: "t1", id: "c", question: "Send?", allow: "Send" }]));
    vi.advanceTimersByTime(70000);
    expect(pet.dataset.pose).toBe("ask");
    show(initialState());
    show.visibility(false);
    expect(vi.getTimerCount()).toBe(0);
    show.configure({ mascotMotion: "still", mascotOpacity: "soft" });
    expect(pet.dataset).toMatchObject({ motion: "still", opacity: "soft" });
  } finally {
    vi.useRealTimers();
  }
});

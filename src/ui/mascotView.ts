import type { OverlayState } from "../core/overlayState";
import { attachDrag, type DragCommands } from "./barDrag";
import type { Schedule } from "./barSizer";
import { fill, textIn } from "../i18n";
import { el } from "./dom";
import { frameFor, type OverlayFrame } from "../core/overlayFrame";
import type { Invoker } from "./shellSync";

import dragon from "../mascot/dragon.svg?raw";
import { companion } from "../mascot/state";
import type { Settings } from "../settings/api";
export { poseFor, type Pose } from "../mascot/state";

const MASCOT_DRAG: DragCommands = { begin: "begin_mascot_drag", move: "drag_mascot", end: "end_mascot_drag" };

/** Only bundled vector artwork enters this document. Text from tasks remains a plain accessible label. */
export function createMascotView(root: HTMLElement, shell: Invoker, schedule: Schedule) {
  const svg = new DOMParser().parseFromString(dragon.replace(/>\s+</g, "><"), "image/svg+xml").documentElement;
  const button = el("button", { type: "button", class: "mascot", "data-motion": "full" }, [document.importNode(svg, true)]);
  const pet = companion(button);
  const wasDragged = attachDrag(button, shell, MASCOT_DRAG, () => true, schedule);
  button.addEventListener("click", (event) => {
    // A click from the keyboard has no detail, and follows no press.
    if (event.detail === 0 || !wasDragged()) void shell.invoke("mascot_clicked");
  });
  button.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    void shell.invoke("mascot_menu");
  });
  root.replaceChildren(button);
  const show = (state: OverlayState | OverlayFrame): void => {
    const line = "line" in state ? state.line : frameFor(state).line;
    pet.update(state.phase);
    root.lang = state.uiLocale;
    const { mascot } = textIn(state.uiLocale).bar;
    button.setAttribute("aria-label", line === "" ? mascot.ready : fill(mascot.now, { line }));
  };
  return Object.assign(show, {
    visibility: pet.visibility,
    configure(settings: Pick<Settings, "mascotMotion" | "mascotOpacity">) {
      button.dataset["motion"] = settings.mascotMotion ?? "full";
      button.dataset["opacity"] = settings.mascotOpacity ?? "opaque";
    },
  });
}

import type { OverlayState } from "./overlayState";
import { shownGuide } from "./ring";
import { textIn } from "../i18n";
import { messageWords, questionOf, titleOf } from "../ui/ownWords";

/** Explicit allow-list for the two read-only windows. Never serialize the bar, task history or voice session. */
export type OverlayFrame = Pick<OverlayState, "phase" | "uiLocale" | "guide"> & { line: string };

export function frameFor(state: OverlayState): OverlayFrame {
  return { phase: state.phase, uiLocale: state.uiLocale, guide: shownGuide(state), line: headline(state) };
}

function headline(state: OverlayState): string {
  const { mascot } = textIn(state.uiLocale).bar;
  switch (state.phase) {
    case "idle":
      return "";
    case "prompt":
      return mascot.listening;
    case "thinking":
      return mascot.thinking;
    case "working":
      return state.step === null ? mascot.working : titleOf(state.step, state.uiLocale);
    case "guiding":
      return state.guide === null ? mascot.guiding : titleOf(state.guide, state.uiLocale);
    case "confirm":
      return questionOf(state);
    default:
      return messageWords(state);
  }
}

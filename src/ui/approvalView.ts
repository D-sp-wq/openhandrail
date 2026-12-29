import { PICTURE_MAX_SIDE, type AskPart, type OverlayState } from "../core/overlayState";
import { isPreviewDataUrl } from "../core/protocol";
import { el, setAttr, setShown, setText } from "./dom";
import type { Seeing } from "./view";

/** How long an edge of a question's part must stay in view, without a break, before it counts as seen. */
export const SEEN_AFTER_MS = 500;

/** The picture an open question may carry; nothing else ever becomes its `src`. */
export function confirmPreview(state: OverlayState): string {
  const confirm = state.phase === "confirm" ? state.confirm : null;
  if (confirm === null || confirm.picture === "missing") return "";
  return isPreviewDataUrl(confirm.preview) ? confirm.preview : "";
}

const fitsOnScreen = (image: HTMLImageElement): boolean =>
  image.naturalWidth > 0 &&
  image.naturalHeight > 0 &&
  image.naturalWidth <= PICTURE_MAX_SIDE &&
  image.naturalHeight <= PICTURE_MAX_SIDE;

/**
 * A question's picture, under the question and never over its buttons. It says whether it could be drawn:
 * only a picture that loaded, at most `PICTURE_MAX_SIDE` pixels each way, counts as shown.
 * It is in the page only while the question is open; once it closes the picture is let go.
 */
export class Preview {
  readonly node: HTMLElement;
  /** The picture drawn now, if any. */
  image: HTMLImageElement | null = null;
  private shown = "";

  constructor(
    private readonly parent: HTMLElement,
    private readonly before: () => Node | null,
    private readonly report: (id: string, shown: boolean) => void,
  ) {
    this.node = el("div", { class: "preview" });
  }

  /** What stands for the picture in the page: the picture, or its empty frame. */
  drawn(): HTMLElement {
    return this.image === null ? this.node : this.image;
  }

  update(source: string, id: string, alt: string): void {
    if (source === "") {
      this.node.remove();
      this.image?.removeAttribute("src");
      this.image = null;
      this.shown = "";
      return;
    }
    const key = `${id}\n${source}`;
    if (key !== this.shown) {
      this.image?.removeAttribute("src");
      // A new image for each question, so a late answer from an earlier one names that one's id.
      const image = el("img", { alt, "data-part": "preview", draggable: "false" });
      // A picture let go of since says nothing: only the one in the page now can be shown.
      image.addEventListener("load", () => this.image === image && this.report(id, fitsOnScreen(image)));
      image.addEventListener("error", () => this.image === image && this.report(id, false));
      image.setAttribute("src", source);
      this.node.replaceChildren(image);
      this.image = image;
      this.shown = key;
    }
    if (this.image !== null) setAttr(this.image, "alt", alt);
    if (this.node.parentNode !== this.parent) this.parent.insertBefore(this.node, this.before());
  }
}

/** A stretch of a part, in px from its top. */
type Stretch = { from: number; to: number };

/** What is left of `whole` outside all of `gone`, in order. */
function without(whole: Stretch[], gone: Stretch[]): Stretch[] {
  return gone.reduce(
    (left, { from, to }) =>
      left.flatMap((one) =>
        [
          { from: one.from, to: Math.min(one.to, from) },
          { from: Math.max(one.from, to), to: one.to },
        ].filter((rest) => rest.to - rest.from > 0.01),
      ),
    whole,
  );
}

/** The same stretches with those that touch made one, in order. */
function joined(all: Stretch[]): Stretch[] {
  const out: Stretch[] = [];
  for (const { from, to } of [...all].sort((a, b) => a.from - b.from)) {
    const last = out[out.length - 1];
    if (last !== undefined && from <= last.to + 0.01) last.to = Math.max(last.to, to);
    else out.push({ from, to });
  }
  return out;
}

/** Whether a part has kept its height, but for the rounding of a scroll position. */
const sameHeight = (a: number, b: number): boolean => Math.abs(a - b) < 0.5;

/** What was seen of a part of this height, and since when the rest that is in view has been so without a break. */
type Sight = { height: number; seen: Stretch[]; waiting: (Stretch & { since: number })[] };

/**
 * Which parts of a question have been within the panel's visible scroll area: a part counts once every stretch of it,
 * from its top to its bottom, has stayed inside for `SEEN_AFTER_MS` without a break, at the same time or as the person
 * scrolled. A part taller than the area counts once it was scrolled through; a jump from its top to its end leaves the
 * middle unseen. A stretch that leaves the area, or a page that stops being visible, starts its wait again; scrolling
 * that keeps it inside does not. A part whose height changes was laid out anew and starts from nothing. The question's
 * buttons, which stay at the bottom of the area, cover what is under them. A part, or an area, with no height is not
 * seen.
 */
export class SeenParts {
  private id = "";
  private wanted: [AskPart, HTMLElement][] = [];
  private readonly sights = new Map<AskPart, Sight>();
  /** When the next look for a wait to end is due, if one is. */
  private dueAt: number | null = null;
  private waiting = false;
  /** The question whose parts were last looked for on a page that could be seen and was laid out. */
  private looked = "";

  constructor(
    private readonly scroller: HTMLElement,
    private readonly cover: HTMLElement,
    private readonly seeing: Seeing,
    private readonly report: (id: string, part: AskPart) => void,
    private readonly checked: () => void,
    /** Content may have moved, whether or not a part is watched. */
    private readonly moved: () => void,
  ) {
    scroller.addEventListener("scroll", () => this.check(), { passive: true });
    if (typeof ResizeObserver === "function") {
      // The area, what it holds (steps unfolding, a turn added) and the pinned footer: content can move with no scroll
      // and no change to the area's own size.
      const sizes = new ResizeObserver(() => this.check());
      for (const node of [scroller, cover, ...scroller.children]) sizes.observe(node);
    }
    seeing.onShown?.(() => this.check());
    seeing.onHidden?.(() => this.stopWaiting());
  }

  /** Watches these parts of the question `id`, those not seen yet; for another question, from the start. */
  watch(id: string, parts: [AskPart, HTMLElement][]): void {
    if (id !== this.id) {
      this.sights.clear();
      this.looked = "";
    }
    this.id = id;
    this.wanted = parts;
    if (id === "" || parts.length === 0 || this.waiting) return;
    this.waiting = true;
    this.seeing.later(() => {
      this.waiting = false;
      this.check();
    });
  }

  /** Looks now: the view moved content (steps folded or unfolded) and a part may have left the area or come in. */
  relook(): void {
    this.check();
  }

  /** The question left the panel: whatever was seen of it counts for nothing. */
  forget(): void {
    this.watch("", []);
  }

  /** True once the parts of the question `id` have been looked for at least once, on a page that could be seen. */
  hasLooked(id: string): boolean {
    return id !== "" && this.looked === id;
  }

  /**
   * The visible band: the scroll area above the footer pinned over its bottom. A footer that covers the whole area
   * leaves no band (null), as does an area with no height.
   */
  private band(): { top: number; bottom: number } | null {
    const area = this.seeing.edges(this.scroller);
    const cover = this.seeing.edges(this.cover);
    const covers = cover.bottom > cover.top && cover.bottom > area.top;
    const bottom = covers ? Math.min(area.bottom, Math.max(area.top, cover.top)) : area.bottom;
    return bottom - area.top > 0 ? { top: area.top, bottom } : null;
  }

  /**
   * How far to scroll, up (negative) or down, to bring the first part not yet seen, in the page's order, towards
   * view: at most one band's height less `overlap`, and within `room` (how far the area can scroll each way).
   * 0 when every part was seen or none can be brought nearer. It only measures: seeing is still `check`'s alone.
   */
  towardUnseen(room: { up: number; down: number }, overlap: number): number {
    const band = this.band();
    if (band === null) return 0;
    const page = Math.max(band.bottom - band.top - overlap, overlap);
    const margin = Math.min(8, (band.bottom - band.top) / 4);
    const parts = this.wanted
      .map(([part, node]) => ({ part, box: this.seeing.edges(node) }))
      .filter(({ box }) => box.bottom - box.top > 0)
      .sort((a, b) => a.box.top - b.box.top);
    for (const { part, box } of parts) {
      // The first stretch neither seen nor in view now.
      const [next] = without(this.unseen(part, box.bottom - box.top), [{ from: band.top - box.top - 1, to: band.bottom - box.top + 1 }]);
      if (next === undefined) continue;
      const from = box.top + next.from;
      const to = box.top + next.to;
      const delta =
        from >= band.bottom
          ? // Below: towards the part's bottom, but not past where the stretch begins.
            Math.min(box.bottom - band.bottom + margin, from - band.top - margin)
          : // Above: towards the part's top, but not past where the stretch ends.
            Math.max(box.top - band.top - margin, to - band.bottom + margin);
      const moved = Math.max(-Math.min(page, room.up), Math.min(delta, page, room.down));
      if (Math.abs(moved) >= 1) return moved;
    }
    return 0;
  }

  /** The stretches of a part of this height that do not count as seen yet. */
  private unseen(part: AskPart, height: number): Stretch[] {
    const sight = this.sights.get(part);
    return without([{ from: 0, to: height }], sight !== undefined && sameHeight(sight.height, height) ? sight.seen : []);
  }

  /** No wait goes on; what was seen stays seen. */
  private stopWaiting(): void {
    for (const sight of this.sights.values()) sight.waiting = [];
  }

  /** True while all that is not yet seen is inside the area, only waiting for its time: there is nothing to scroll to. */
  onlyWaiting(): boolean {
    const parts = this.wanted
      .map(([part]) => this.sights.get(part))
      .filter((sight) => sight === undefined || without([{ from: 0, to: sight.height }], sight.seen).length > 0);
    return (
      parts.length > 0 &&
      parts.every(
        (sight) =>
          sight !== undefined && without([{ from: 0, to: sight.height }], [...sight.seen, ...sight.waiting]).length === 0,
      )
    );
  }

  private check(): void {
    this.moved();
    if (this.id === "" || this.wanted.length === 0) return;
    // Nothing on a page that cannot be seen has been looked at, however it is laid out, and no wait goes on.
    if (this.seeing.hidden?.() === true) {
      this.stopWaiting();
      return;
    }
    const band = this.band();
    if (band === null) {
      this.stopWaiting();
      return;
    }
    this.looked = this.id;
    const now = this.seeing.now();
    let due: number | null = null;
    for (const [part, node] of this.wanted) {
      const { top, bottom } = this.seeing.edges(node);
      const height = bottom - top;
      if (height <= 0) {
        const sight = this.sights.get(part);
        if (sight !== undefined) sight.waiting = [];
        continue;
      }
      let sight = this.sights.get(part);
      if (sight === undefined || !sameHeight(sight.height, height)) sight = { height, seen: [], waiting: [] };
      this.sights.set(part, sight);
      const view = { from: Math.max(0, band.top - top - 1), to: Math.min(height, band.bottom - top + 1) };
      // What left the area did so at some moment since the last look: when is not known (a scroll event or a timer can
      // come late), so however long ago its wait began, it does not count, and its wait starts again.
      const stayed = sight.waiting
        .map(({ from, to, since }) => ({ from: Math.max(from, view.from), to: Math.min(to, view.to), since }))
        .filter(({ from, to }) => to > from);
      const come = view.to > view.from ? without([view], [...sight.seen, ...stayed]) : [];
      const waiting = [...stayed, ...come.map((one) => ({ ...one, since: now }))];
      sight.seen = joined([...sight.seen, ...waiting.filter(({ since }) => now - since >= SEEN_AFTER_MS)]);
      sight.waiting = waiting.filter(({ since }) => now - since < SEEN_AFTER_MS);
      for (const { since } of sight.waiting) due = Math.min(due ?? Infinity, since + SEEN_AFTER_MS);
      if (this.unseen(part, height).length === 0) this.report(this.id, part);
    }
    this.lookAgainAt(due);
    this.checked();
  }

  /** Looks again when the earliest wait in progress ends, unless a look is already due by then. */
  private lookAgainAt(due: number | null): void {
    if (due === null || (this.dueAt !== null && this.dueAt <= due)) return;
    this.dueAt = due;
    this.seeing.after(Math.max(0, due - this.seeing.now()), () => {
      if (this.dueAt === due) this.dueAt = null;
      this.check();
    });
  }
}

/** A labelled part of a question: who says it, then what is said, always as plain text. */
export class AskBlock {
  readonly node: HTMLElement;
  private readonly label: HTMLElement;

  constructor(
    part: string,
    readonly body: HTMLElement,
  ) {
    this.label = el("span", { class: "ask-label" });
    this.node = el("div", { class: `ask-block ${part}`, "data-part": part }, [this.label, body]);
  }

  labelled(label: string): void {
    setText(this.label, label);
  }

  labelShown(shown: boolean): void {
    setShown(this.label, shown);
  }
}

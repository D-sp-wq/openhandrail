import { expect, it } from "vitest";
import { HistoryDrawer } from "../src/ui/historyDrawer";
import type { HistoryItem } from "../src/settings/api";

it("ignores an older history read that finishes after reopening in another language", async () => {
  const replies: ((items: HistoryItem[]) => void)[] = [];
  const drawer = new HistoryDrawer(() => new Promise(resolve => replies.push(resolve)), () => {});
  drawer.update(true, false, "en");
  await Promise.resolve();
  drawer.update(false, false, "en");
  drawer.update(true, false, "zh-CN");
  await Promise.resolve();
  const entry = { mode: "act", steps: 1, atMs: Date.now(), outcome: "done", summary: "" };
  replies[1]!([{ ...entry, request: "最新任务" }]);
  await Promise.resolve();
  replies[0]!([{ ...entry, request: "旧任务" }]);
  await Promise.resolve();
  expect(drawer.node.textContent).toContain("最新任务");
  expect(drawer.node.textContent).not.toContain("旧任务");
});

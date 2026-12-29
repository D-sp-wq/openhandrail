import { expect, it } from "vitest";
import { initialState } from "../src/core/overlayState";
import { createShellSync } from "../src/ui/shellSync";

it("sends one visible update for 100 draft edits, without forwarding the typed text", () => {
  const sent: unknown[] = [];
  const sync = createShellSync({ async invoke(command, args) { if (command === "forward_state") sent.push(args); } });
  const start = initialState();
  for (let i = 0; i < 100; i++) sync({ ...start, phase: "prompt", draft: "草稿" + i });
  expect(JSON.stringify(sent)).not.toContain("草稿");
  expect(sent).toHaveLength(1);
  sync({ ...start, phase: "prompt", uiLocale: "zh-CN" });
  expect(sent).toHaveLength(2);
  sync(start);
  expect(sent).toHaveLength(3);
});

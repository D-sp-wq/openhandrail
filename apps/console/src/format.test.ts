import { describe, expect, it } from "vitest";
import {
  decisionLabel,
  eventDetail,
  formatClock,
  isActive,
  isTerminal,
  riskLabel,
  shortId,
  statusDetail,
  statusLabel,
  stepStateLabel,
  verificationLabel,
} from "./format";
import type { TaskEvent } from "./types";

describe("display vocabulary", () => {
  it("keeps dry-run and unverified results distinct from verified completion", () => {
    expect(statusLabel("waiting_approval")).toBe("等待审批");
    expect(verificationLabel("verified")).toBe("状态已验证");
    expect(verificationLabel("dry_run")).toBe("仅演练");
    expect(verificationLabel("guide_only")).toBe("仅指导");
    expect(statusDetail("completed", "dry_run")).toBe("仅演练");
    expect(statusDetail("failed", "unverified")).toBe("安全失败");
    expect(riskLabel("external_side_effect")).toBe("外部副作用");
    expect(decisionLabel("prohibit")).toBe("硬性禁止");
  });

  it("classifies active and terminal states", () => {
    expect(isTerminal("completed")).toBe(true);
    expect(isTerminal("stopped")).toBe(true);
    expect(isTerminal("waiting_approval")).toBe(false);
    expect(isActive("paused")).toBe(true);
    expect(isActive("failed")).toBe(false);
  });

  it("formats clocks, ids and step states", () => {
    expect(formatClock(119.2)).toBe("1:59");
    expect(formatClock(-5)).toBe("0:00");
    expect(shortId("task_0123456789abcdef")).toBe("task_01…abcdef");
    expect(stepStateLabel("waiting_approval")).toBe("等待审批");
  });
});

describe("event detail", () => {
  const event = (type: string, payload: Record<string, unknown>): TaskEvent => ({
    seq: 1,
    type,
    timestamp: "2026-12-26T10:00:00.000Z",
    payload,
  });

  it("extracts concise details without throwing on partial payloads", () => {
    expect(eventDetail(event("plan.created", { step_count: 3, summary: "计划" }))).toBe("3 个步骤 · 计划");
    expect(eventDetail(event("approval.resolved", { decision: "approve_once", step_seq: 2 }))).toBe(
      "批准一次 · 步骤 #3",
    );
    expect(eventDetail(event("approval.resolved", { decision: "expired", step_seq: 0 }))).toBe(
      "已过期 · 步骤 #1",
    );
    expect(eventDetail(event("action.completed", { summary: "已发送", error_code: "X" }))).toBe(
      "已发送 · X",
    );
    expect(eventDetail(event("unknown.event", {}))).toBe("");
  });
});

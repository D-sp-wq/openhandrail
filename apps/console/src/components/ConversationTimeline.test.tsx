import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { TaskEvent } from "../types";
import { makeTask } from "../test/fixtures";
import {
  ConversationTimeline,
  buildConversationEntries,
  composeFollowUpGoal,
} from "./ConversationTimeline";

const events: TaskEvent[] = [
  { seq: 1, type: "task.created", timestamp: "2026-12-26T10:00:00.000Z", payload: {} },
  {
    seq: 2,
    type: "observation.captured",
    timestamp: "2026-12-26T10:00:00.100Z",
    payload: { summary: "沙盒桌面", element_count: 5 },
  },
  {
    seq: 3,
    type: "plan.created",
    timestamp: "2026-12-26T10:00:00.200Z",
    payload: { summary: "计划摘要", step_count: 1 },
  },
  {
    seq: 4,
    type: "action.completed",
    timestamp: "2026-12-26T10:00:01.000Z",
    payload: { action_summary: "打开 calculator" },
  },
  {
    seq: 5,
    type: "observation.checked",
    timestamp: "2026-12-26T10:00:01.500Z",
    payload: { element_count: 5 },
  },
  {
    seq: 6,
    type: "task.completed",
    timestamp: "2026-12-26T10:00:02.000Z",
    payload: { verification: "verified", result_summary: "完成并验证。" },
  },
];

describe("buildConversationEntries", () => {
  it("renders user goal, phase broadcasts and a verified receipt", () => {
    const entries = buildConversationEntries(makeTask(), events);
    expect(entries.map((e) => e.phase)).toEqual([
      "user",
      "observe",
      "plan",
      "execute",
      "verify",
      "receipt",
    ]);
    expect(entries[0].title).toBe("用计算器计算 12 × 7");
    expect(entries.at(-1)?.title).toContain("通过环境状态验证");
  });

  it("shows waiting-approval entry instead of a receipt while pending", () => {
    const task = makeTask({
      status: "waiting_approval",
      verification: "unverified",
      result_summary: "",
      pending_approval: {
        step_seq: 0,
        title: "发送消息",
        action: { type: "type_text", text: "hi" },
        action_summary: "发送消息 hi",
        action_hash: "abc",
        risk: "external_side_effect",
        rule_id: "approval.external_side_effect",
        reasons: [],
        requested_at: "2026-12-26T10:00:01.000Z",
        expires_at: "2026-12-26T10:02:01.000Z",
      },
    });
    const entries = buildConversationEntries(task, events.slice(0, 3));
    expect(entries.at(-1)?.phase).toBe("approval");
    expect(entries.some((e) => e.phase === "receipt")).toBe(false);
  });
});

describe("ConversationTimeline", () => {
  it("embeds the approval slot inside the conversation flow", () => {
    render(
      <ConversationTimeline
        task={makeTask({ status: "waiting_approval", result_summary: "" })}
        events={events.slice(0, 3)}
        approvalSlot={<div>审批卡占位</div>}
      />,
    );
    expect(screen.getByLabelText("对话时间线")).toBeInTheDocument();
    expect(screen.getByText("审批卡占位")).toBeInTheDocument();
    expect(screen.getByText("我先看一下当前环境")).toBeInTheDocument();
  });

  it("follow-up references the previous task goal and result", async () => {
    const onFollowUp = vi.fn();
    render(<ConversationTimeline task={makeTask()} events={events} onFollowUp={onFollowUp} />);
    await userEvent.type(
      screen.getByLabelText(/基于这个任务继续聊/),
      "把结果发给团队",
    );
    await userEvent.click(screen.getByRole("button", { name: /继续/ }));
    expect(onFollowUp).toHaveBeenCalledTimes(1);
    const goal = onFollowUp.mock.calls[0][0] as string;
    expect(goal).toContain("用计算器计算 12 × 7");
    expect(goal).toContain("把结果发给团队");
    expect(goal.length).toBeLessThanOrEqual(2000);
  });

  it("composeFollowUpGoal truncates long context", () => {
    const task = makeTask({ goal: "长".repeat(5000), result_summary: "果".repeat(5000) });
    expect(composeFollowUpGoal(task, "继续").length).toBeLessThanOrEqual(2000);
  });
});

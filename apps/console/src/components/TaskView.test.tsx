import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";
import { TaskView } from "./TaskView";
import { makeEvents, makeStep, makeTask } from "../test/fixtures";

function renderTask(task = makeTask(), overrides: Partial<ComponentProps<typeof TaskView>> = {}) {
  return render(
    <TaskView
      task={task}
      events={makeEvents(task.id)}
      driverName="确定性沙盒 (Demo Sandbox)"
      busyAction={null}
      actionError={null}
      onControl={vi.fn()}
      onResolve={vi.fn()}
      {...overrides}
    />,
  );
}

describe("TaskView", () => {
  it("offers explicit recovery only after an eligible failure", async () => {
    const onControl = vi.fn();
    const checkpoint = { next_step: 1, app: "notes", verified: true, observed_at: "2026-12-27T01:02:03Z",
      prefix_digest: "a", frame_digest: "b" };
    const view = renderTask(makeTask({ status: "failed", checkpoint, can_recover: true }), { onControl });
    expect(onControl).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "从检查点恢复并执行" }));
    expect(onControl).toHaveBeenCalledWith("recover");
    await userEvent.click(screen.getByRole("button", { name: "放弃恢复" }));
    expect(onControl).toHaveBeenCalledWith("stop");
    view.unmount();
    renderTask(makeTask({ status: "stopped", checkpoint, can_recover: false }));
    expect(screen.queryByRole("button", { name: /恢复并执行/ })).toBeNull();
  });

  it("shows verified completion as verified and exposes export", () => {
    renderTask();
    expect(screen.getByText("已执行，并通过环境状态验证")).toBeInTheDocument();
    expect(screen.getAllByText("状态已验证").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("打开 calculator")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /导出任务记录 JSON/ })).toHaveAttribute(
      "href",
      "/api/v1/tasks/task_0123456789abcdef/export",
    );
    expect(screen.getByText(/审计事件流/)).toBeInTheDocument();
  });

  it("shows waiting approval, hash bound card and stop control", async () => {
    const user = userEvent.setup();
    const onControl = vi.fn();
    const onResolve = vi.fn();
    const waiting = makeTask({
      status: "waiting_approval",
      verification: "unverified",
      current_step: 2,
      total_steps: 3,
      result_summary: "",
      plan: [
        makeStep({ index: 0 }),
        makeStep({ index: 1, title: "填写消息", action_summary: "向 message-input 输入「周报已更新」" }),
        makeStep({
          index: 2,
          title: "点击发送",
          state: "waiting_approval",
          verification: "unverified",
          risk: "external_side_effect",
          decision: "require_approval",
          rule_id: "approval.external_side_effect",
          result_summary: "",
          executed_at: null,
        }),
      ],
      pending_approval: {
        step_seq: 2,
        title: "点击发送",
        action: { type: "click_element", element_id: "send-message", label: "发送消息" },
        action_summary: "点击 [发送消息]（send-message）",
        action_hash: "b".repeat(64),
        risk: "external_side_effect",
        rule_id: "approval.external_side_effect",
        reasons: ["该动作可能向外部发送内容、提交表单或产生对外副作用。"],
        requested_at: new Date().toISOString(),
        expires_at: new Date(Date.now() + 120_000).toISOString(),
      },
    });
    renderTask(waiting, { onControl, onResolve });

    expect(screen.getByTestId("approval-card")).toBeInTheDocument();
    expect(screen.getByText("人工把关中")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /批准这一次/ }));
    expect(onResolve).toHaveBeenCalledWith("approve_once");
    await user.click(screen.getByRole("button", { name: /^停止$/ }));
    expect(onControl).toHaveBeenCalledWith("stop");
  });

  it("labels dry-run and guide results without claiming execution", () => {
    const dry = renderTask(
      makeTask({
        mode: "dry_run",
        verification: "dry_run",
        current_step: 0,
        result_summary: "演练完成：已生成 6 个步骤，未执行任何桌面动作。",
        plan: [makeStep({ state: "planned", verification: "unverified", executed_at: null, result_summary: "演练模式：仅预览，未执行。" })],
      }),
    );
    expect(screen.getByText("演练完成，没有执行任何动作")).toBeInTheDocument();
    expect(screen.getByText("仅演练")).toBeInTheDocument();
    dry.unmount();

    const guide = renderTask(
      makeTask({
        mode: "guide",
        verification: "guide_only",
        current_step: 0,
        result_summary: "指导已生成：共 3 个步骤，未执行任何桌面动作。",
        plan: [makeStep({ state: "guide", verification: "unverified", executed_at: null, result_summary: "指导模式：请用户自行按此步骤操作。" })],
      }),
    );
    expect(screen.getByText("指导步骤已生成，没有执行任何动作")).toBeInTheDocument();
    expect(screen.getByText("仅指导")).toBeInTheDocument();
    guide.unmount();
  });

  it("shows hard-block failures with their code and no success language", () => {
    renderTask(
      makeTask({
        status: "failed",
        verification: "unverified",
        error_code: "POLICY_PROHIBITED",
        error_message: "第 2 步「点击永久删除」命中硬性禁止策略：硬性禁止：删除、格式化等不可逆动作不能由 Agent 执行。",
        result_summary: "第 2 步「点击永久删除」命中硬性禁止策略：硬性禁止：删除、格式化等不可逆动作不能由 Agent 执行。",
        current_step: 0,
        plan: [
          makeStep({ index: 0, state: "pending", verification: "unverified", executed_at: null }),
          makeStep({
            index: 1,
            title: "点击永久删除",
            state: "failed",
            verification: "unverified",
            risk: "irreversible",
            decision: "prohibit",
            error_code: "POLICY_PROHIBITED",
            executed_at: null,
          }),
        ],
      }),
    );
    expect(screen.getByText("任务安全失败，未继续执行")).toBeInTheDocument();
    expect(screen.getAllByText("POLICY_PROHIBITED").length).toBeGreaterThan(0);
    expect(screen.queryByText("已执行，并通过环境状态验证")).not.toBeInTheDocument();
  });
});

import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { ApprovalCard } from "./ApprovalCard";
import type { PendingApproval } from "../types";

function approval(overrides: Partial<PendingApproval> = {}): PendingApproval {
  return {
    step_seq: 2,
    title: "点击发送（需要逐次审批）",
    action: { type: "click_element", element_id: "send-message", label: "发送消息" },
    action_summary: "点击 [发送消息]（send-message）",
    action_hash: "a".repeat(64),
    risk: "external_side_effect",
    rule_id: "approval.external_side_effect",
    reasons: ["该动作可能向外部发送内容、提交表单或产生对外副作用。", "批准只对当前动作哈希生效且仅可使用一次。"],
    requested_at: new Date().toISOString(),
    expires_at: new Date(Date.now() + 120_000).toISOString(),
    ...overrides,
  };
}

describe("ApprovalCard", () => {
  it("allows switching back to the bound window or cancelling a desktop approval", () => {
    vi.useFakeTimers();
    try {
      const resolve = vi.fn();
      render(<ApprovalCard approval={approval({ rule_id: "approval.mobile_desktop" })}
        busy={false} error={null} onResolve={resolve} />);
      expect(screen.getByText("a".repeat(64)).closest("details")).not.toHaveAttribute("open");
      fireEvent.click(screen.getByText("3 秒后批准这一次"));
      fireEvent.click(screen.getByText("取消倒计时"));
      act(() => { vi.advanceTimersByTime(3100); });
      expect(resolve).not.toHaveBeenCalled();
      fireEvent.click(screen.getByText("3 秒后批准这一次"));
      act(() => { vi.advanceTimersByTime(3100); });
      expect(resolve).toHaveBeenCalledWith("approve_once");
    } finally { vi.useRealTimers(); }
  });
  it("shows the exact action and one-time decision buttons", async () => {
    const user = userEvent.setup();
    const onResolve = vi.fn();
    render(<ApprovalCard approval={approval()} busy={false} error={null} onResolve={onResolve} />);

    expect(screen.getByTestId("approval-card")).toBeInTheDocument();
    expect(screen.getByText("点击 [发送消息]（send-message）")).toBeInTheDocument();
    expect(screen.getByText("外部副作用")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /批准这一次/ }));
    expect(onResolve).toHaveBeenCalledWith("approve_once");
    await user.click(screen.getByRole("button", { name: /拒绝并终止/ }));
    expect(onResolve).toHaveBeenCalledWith("reject");
  });

  it("shows the screenshot with a target dot for a coordinate click approval", async () => {
    const previewSpy = vi.spyOn(api, "approvalPreview").mockResolvedValue({
      task_id: "task_coord",
      step_seq: 2,
      action_hash: "a".repeat(64),
      x: 0.25,
      y: 0.75,
      label: "登录按钮",
      mime: "image/jpeg",
      width: 800,
      height: 600,
      jpeg: "AAAA",
      frames_persisted: false,
    });
    try {
      render(
        <ApprovalCard
          approval={approval({
            action: { type: "click_at", x: 0.25, y: 0.75, label: "登录按钮" },
            action_summary: "点击坐标 (0.250, 0.750) [登录按钮]",
            rule_id: "approval.coordinate_click",
          })}
          busy={false}
          error={null}
          onResolve={vi.fn()}
          taskId="task_coord"
        />,
      );
      expect(await screen.findByAltText("坐标点击目标预览")).toBeInTheDocument();
      expect(screen.getByAltText("坐标点击目标预览").getAttribute("src")).toBe("data:image/jpeg;base64,AAAA");
      const dot = screen.getByTestId("approval-target-dot");
      expect(dot.style.left).toBe("25%");
      expect(dot.style.top).toBe("75%");
      expect(screen.getByText(/目标：登录按钮 · x=0\.250 · y=0\.750/)).toBeInTheDocument();
      expect(screen.getByText(/执行前会重新抓帧比对/)).toBeInTheDocument();
      expect(previewSpy).toHaveBeenCalledWith("task_coord");
    } finally {
      previewSpy.mockRestore();
    }
  });

  it.each(["click_at", "click_element", "type_text", "open_app"])("requires a loaded visual preview before %s and yields focus", async type => {
    vi.useFakeTimers();
    const resolve = vi.fn();
    const yieldFocus = vi.fn();
    vi.stubGlobal("handrailWindow", { yieldFocus });
    const point = type === "click_at" ? { x: 0.25, y: 0.75 } : null;
    const switching = type === "open_app";
    const pending = approval({ rule_id: "approval.capsule_vision", replan: true,
      action: { type, ...(switching ? { app: "notepad" } : point ?? { element_id: "editor" }) },
      expected_effect: type === "click_element" ? { kind: "appears", role: "edit", name: "正文" } : undefined });
    const preview = vi.spyOn(api, "approvalPreview").mockResolvedValue({
      task_id: "task1", step_seq: pending.step_seq, action_hash: pending.action_hash, mime: "image/jpeg",
      width: 640, height: 480, jpeg: "AAAA", frames_persisted: false, x: point?.x ?? null, y: point?.y ?? null,
      target_rect: point || switching ? null : { x: 0.1, y: 0.2, width: 0.5, height: 0.09 },
    });
    try {
      await act(async () => { render(<ApprovalCard taskId="task1" compact approval={pending}
        onResolve={resolve} busy={false} error={null} />); });
      expect(screen.getByText("3 秒后批准这一次")).toBeDisabled();
      expect(!!screen.queryByTestId("approval-target-dot")).toBe(!!point);
      if (!point && !switching) expect(screen.getByTestId("approval-target-rect").style.width).toBe("50%");
      expect(screen.getByText(/验证通过后会继续发送窗口截图/)).toBeInTheDocument();
      if (switching) {
        expect(screen.getByText("切换前的当前窗口")).toBeInTheDocument();
        expect(screen.getByText(/打开或切换到 notepad/)).toBeInTheDocument();
        expect(screen.queryByText(/点击后不验证业务效果/)).toBeNull();
      }
      if (type === "click_element") expect(screen.getByText(/预期变化/)).toHaveTextContent("正文」(edit) 出现");
      fireEvent.load(screen.getByRole("img"));
      fireEvent.click(screen.getByText("3 秒后批准这一次"));
      act(() => { vi.advanceTimersByTime(2999); });
      expect(resolve).not.toHaveBeenCalled();
      act(() => { vi.advanceTimersByTime(1); });
      expect(yieldFocus).toHaveBeenCalledOnce();
      expect(resolve).toHaveBeenCalledWith("approve_once");
    } finally {
      vi.unstubAllGlobals();
      vi.useRealTimers();
      preview.mockRestore();
    }
  });

  it.each([null, { x: 0.4, y: 0.2, width: 0.75, height: 0.15 }])(
    "blocks visual control actions without a valid target box (%j)", async target_rect => {
      const pending = approval({ rule_id: "approval.capsule_vision" });
      const preview = vi.spyOn(api, "approvalPreview").mockResolvedValue({
        task_id: "task1", step_seq: pending.step_seq, action_hash: pending.action_hash, mime: "image/jpeg",
        width: 640, height: 480, jpeg: "AAAA", frames_persisted: false, x: null, y: null, target_rect,
      });
      try {
        render(<ApprovalCard taskId="task1" compact approval={pending} onResolve={vi.fn()} busy={false} error={null} />);
        expect(await screen.findByText(/预览不可用/)).toBeInTheDocument();
        expect(screen.getByText("3 秒后批准这一次")).toBeDisabled();
        expect(screen.getByText("拒绝并终止")).toBeEnabled();
      } finally { preview.mockRestore(); }
    },
  );

  it("rejects mismatched visual frames without disabling rejection", async () => {
    const pending = approval({ rule_id: "approval.capsule_vision" });
    const preview = vi.spyOn(api, "approvalPreview").mockResolvedValue({
      task_id: "task1", step_seq: pending.step_seq, action_hash: "wrong", mime: "image/jpeg",
      width: 640, height: 480, jpeg: "AAAA", frames_persisted: false, x: null, y: null,
    });
    try {
      render(<ApprovalCard taskId="task1" compact approval={pending} onResolve={vi.fn()} busy={false} error={null} />);
      expect(await screen.findByText(/预览不可用/)).toBeInTheDocument();
      expect(screen.queryByRole("img")).toBeNull();
      expect(screen.getByText("3 秒后批准这一次")).toBeDisabled();
      expect(screen.getByText("拒绝并终止")).toBeEnabled();
    } finally { preview.mockRestore(); }
  });

  it("explains when a coordinate click preview is unavailable", async () => {
    const previewSpy = vi.spyOn(api, "approvalPreview").mockRejectedValue(new Error("gone"));
    try {
      render(
        <ApprovalCard
          approval={approval({
            action: { type: "click_at", x: 0.5, y: 0.5, label: "目标" },
            rule_id: "approval.coordinate_click",
          })}
          busy={false}
          error={null}
          onResolve={vi.fn()}
          taskId="task_coord"
        />,
      );
      expect(await screen.findByText(/预览不可用（画面已变化、审批已失效或未启用 --vision）/)).toBeInTheDocument();
    } finally {
      previewSpy.mockRestore();
    }
  });

  it("disables decisions when busy or expired", async () => {
    const user = userEvent.setup();
    const onResolve = vi.fn();
    const { rerender } = render(
      <ApprovalCard approval={approval()} busy error={null} onResolve={onResolve} />,
    );
    expect(screen.getByRole("button", { name: /批准这一次/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /拒绝并终止/ })).toBeDisabled();

    rerender(
      <ApprovalCard
        approval={approval({ expires_at: new Date(Date.now() - 5_000).toISOString() })}
        busy={false}
        error="审批已过期，任务已安全失败。"
        onResolve={onResolve}
      />,
    );
    expect(screen.getByText("审批已过期")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /批准这一次/ })).toBeDisabled();
    expect(screen.getByRole("alert")).toHaveTextContent("审批已过期，任务已安全失败。");
    await user.click(screen.getByRole("button", { name: /批准这一次/ }));
    expect(onResolve).not.toHaveBeenCalled();
  });
});

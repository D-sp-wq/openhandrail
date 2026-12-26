import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { TaskComposer } from "./TaskComposer";
import { providersFixture } from "../test/fixtures";

describe("TaskComposer", () => {
  it("submits a goal with the selected mode and provider", async () => {
    const user = userEvent.setup();
    const onCreate = vi.fn();
    const onOpenSettings = vi.fn();
    render(
      <TaskComposer
        providers={providersFixture}
        driverName="确定性沙盒 (Demo Sandbox)"
        realInput={false}
        busy={false}
        error={null}
        onCreate={onCreate}
        onOpenSettings={onOpenSettings}
      />,
    );

    const submit = screen.getByRole("button", { name: /开始任务/ });
    expect(submit).toBeDisabled();

    await user.click(screen.getByRole("button", { name: /便签 · 保存草稿/ }));
    expect(screen.getByLabelText("任务目标")).toHaveValue("在便签里写下：确认周四发布并保存草稿");

    await user.click(screen.getByRole("radio", { name: /演练/ }));
    expect(screen.getByRole("radio", { name: /演练/ })).toHaveAttribute("aria-checked", "true");

    await user.click(screen.getByRole("button", { name: /开始任务/ }));
    expect(onCreate).toHaveBeenCalledWith({
      goal: "在便签里写下：确认周四发布并保存草稿",
      mode: "dry_run",
      provider_id: "demo",
    });
  });

  it("blocks unconfigured providers and opens settings for the selected provider", async () => {
    const user = userEvent.setup();
    const onCreate = vi.fn();
    const onOpenSettings = vi.fn();
    render(
      <TaskComposer
        providers={providersFixture}
        driverName="确定性沙盒 (Demo Sandbox)"
        realInput={false}
        busy={false}
        error={null}
        onCreate={onCreate}
        onOpenSettings={onOpenSettings}
      />,
    );

    await user.type(screen.getByLabelText("任务目标"), "帮我整理文件");
    await user.selectOptions(screen.getByLabelText("模型 Provider"), "openai");
    expect(screen.getByText("未配置")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /开始任务/ })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: /模型设置/ }));
    expect(onOpenSettings).toHaveBeenCalledWith("openai");
    expect(onCreate).not.toHaveBeenCalled();
  });

  it("shows a submission error without hiding the form", () => {
    render(
      <TaskComposer
        providers={providersFixture}
        driverName="确定性沙盒 (Demo Sandbox)"
        realInput={false}
        busy={false}
        error="演示 Provider 不支持这个目标。"
        onCreate={vi.fn()}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("演示 Provider 不支持这个目标。");
    expect(screen.getByLabelText("任务目标")).toBeInTheDocument();
  });
});

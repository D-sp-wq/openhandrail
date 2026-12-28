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
        realInput={false}
        busy={false}
        error={null}
        onCreate={onCreate}
        onOpenSettings={onOpenSettings}
      />,
    );

    const submit = screen.getByRole("button", { name: /开始任务/ });
    expect(submit).toBeDisabled();

    await user.type(screen.getByLabelText("任务目标"), "在便签里写下：确认周四发布并保存草稿");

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
        realInput={false}
        busy={false}
        error={null}
        onCreate={onCreate}
        onOpenSettings={onOpenSettings}
      />,
    );

    await user.type(screen.getByLabelText("任务目标"), "帮我整理文件");
    await user.selectOptions(screen.getByLabelText("模型"), "openai");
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
        realInput={false}
        busy={false}
        error="演示 Provider 不支持这个目标。"
        onCreate={vi.fn()}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: "配置其他模型" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("演示 Provider 不支持这个目标。");
    expect(screen.getByLabelText("任务目标")).toBeInTheDocument();
  });

  it("starts the no-key demo in one click without an API key", async () => {
    const user = userEvent.setup();
    const onCreate = vi.fn();
    render(
      <TaskComposer
        providers={providersFixture}
        realInput={false}
        busy={false}
        error={null}
        onCreate={onCreate}
        onOpenSettings={vi.fn()}
      />,
    );

    await user.click(screen.getByRole("button", { name: /免 Key 一键体验/ }));
    expect(onCreate).toHaveBeenCalledWith({
      goal: "在便签写入“周报要点”并保存草稿，然后给团队发送消息：周报已更新",
      mode: "act",
      provider_id: "demo",
    });
  });

  it("hides the no-key demo entry for real desktop input and compact mode", () => {
    const { rerender } = render(
      <TaskComposer
        providers={providersFixture}
        realInput
        busy={false}
        error={null}
        onCreate={vi.fn()}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.queryByRole("button", { name: /免 Key 一键体验/ })).not.toBeInTheDocument();

    rerender(
      <TaskComposer
        providers={providersFixture}
        realInput={false}
        busy={false}
        error={null}
        compact
        onCreate={vi.fn()}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.queryByRole("button", { name: /免 Key 一键体验/ })).not.toBeInTheDocument();
  });
});

it("restores a submitted provider only while configured", async () => {
  const user = userEvent.setup();
  const props = { realInput: false, busy: false, error: null, onCreate: vi.fn(), onOpenSettings: vi.fn() };
  const enabled = providersFixture.map(p => ({ ...p, config: { ...p.config, configured: true } }));
  try {
    const first = render(<TaskComposer {...props} providers={enabled} />);
    await user.selectOptions(screen.getByRole("combobox"), "openai");
    await user.type(screen.getByLabelText("任务目标"), "打开记事本");
    await user.click(screen.getByRole("button", { name: /开始任务/ }));
    first.unmount();
    const next = render(<TaskComposer {...props} providers={enabled} />);
    expect(screen.getByRole("combobox")).toHaveValue("openai");
    next.unmount();
    for (const change of [{ revision: 42 }, { model: "new-name" }, { base_url: "https://new.example.org" }, { base_url: "https://api.openai.com/v2", endpoint_id: "changed" }, { base_url: "https://api.openai.com/v2" }]) {
      const changed = enabled.map(p => ({ ...p, config: { ...p.config, ...change } }));
      const view = render(<TaskComposer {...props} providers={changed} />);
      expect(screen.getByRole("combobox")).toHaveValue("demo");
      view.unmount();
    }
    render(<TaskComposer {...props} providers={providersFixture} />);
    expect(screen.getByRole("combobox")).toHaveValue("demo");
  } finally {
    localStorage.removeItem("openhandrail.lastProvider");
  }
});

it("offers a configured alternative without submitting or losing the goal", async () => {
  const user = userEvent.setup();
  const onCreate = vi.fn();
  const other = { ...providersFixture[1], id: "other", display_name: "备用模型",
    config: { ...providersFixture[1].config, configured: true, has_api_key: true, key_source: "keyring" as const } };
  render(<TaskComposer providers={[...providersFixture, other]} realInput={false} busy={false}
    error="演示模型不支持" onCreate={onCreate} onOpenSettings={vi.fn()} />);
  await user.type(screen.getByLabelText("任务目标"), "保留草稿");
  await user.click(screen.getByRole("button", { name: "切换至 备用模型" }));
  expect(screen.getByRole("combobox")).toHaveValue("other");
  expect(screen.getByLabelText("任务目标")).toHaveValue("保留草稿");
  expect(screen.queryByText(/密钥保存在当前服务会话/)).toBeNull();
  expect(onCreate).not.toHaveBeenCalled();
});

it.each(["act", "dry_run", "guide"] as const)("keeps %s on retry without automatic submission", async mode => {
  const user = userEvent.setup();
  const onCreate = vi.fn();
  const props = { providers: providersFixture, realInput: false, busy: false, error: null,
    onCreate, onOpenSettings: vi.fn() };
  const view = render(<TaskComposer key="retry" {...props}
    initialDraft={{ goal: "保留草稿", providerId: "demo", mode }} />);
  expect(onCreate).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: /开始任务/ }));
  expect(onCreate).toHaveBeenCalledWith({ goal: "保留草稿", provider_id: "demo", mode });
  view.rerender(<TaskComposer key="fresh" {...props} />);
  expect(screen.getByLabelText("任务目标")).toHaveValue("");
});

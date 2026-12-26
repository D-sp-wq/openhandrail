import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { providersFixture, systemFixture } from "../test/fixtures";
import { SettingsDialog } from "./SettingsDialog";

describe("SettingsDialog", () => {
  it("saves provider config without persisting the API key in the UI", async () => {
    const user = userEvent.setup();
    const configure = vi.spyOn(api, "configureProvider").mockResolvedValue({
      ...providersFixture[1],
      config: {
        model: "gpt-test",
        base_url: "https://api.openai.com/v1",
        has_api_key: true,
        key_source: "session",
        configured: true,
      },
    });
    const onProvidersChanged = vi.fn(async () => undefined);
    render(
      <SettingsDialog
        open
        tab="providers"
        initialProviderId="openai"
        providers={providersFixture}
        system={systemFixture}
        onClose={vi.fn()}
        onTabChange={vi.fn()}
        onProvidersChanged={onProvidersChanged}
      />,
    );

    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText("待真实连通验证")).toBeInTheDocument();
    expect(screen.getByText("图像输入")).toBeInTheDocument();
    expect(screen.getAllByText("未实现").length).toBeGreaterThanOrEqual(3);
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.getByText(/系统钥匙串持久化尚未实现/)).toBeInTheDocument();

    await user.type(screen.getByLabelText(/模型 ID/), "gpt-test");
    await user.type(screen.getByLabelText(/API Key/), "sk-ui-secret-1234");
    await user.click(screen.getByRole("button", { name: /保存配置/ }));

    await waitFor(() => expect(configure).toHaveBeenCalledTimes(1));
    expect(configure).toHaveBeenCalledWith("openai", {
      model: "gpt-test",
      base_url: "https://api.openai.com/v1",
      api_key: "sk-ui-secret-1234",
    });
    expect(await screen.findByText("已保存，密钥仅保留在当前服务会话内存，重启即失效。")).toBeInTheDocument();
    expect(onProvidersChanged).toHaveBeenCalledTimes(1);
    expect(screen.queryByDisplayValue("sk-ui-secret-1234")).not.toBeInTheDocument();
  });

  it("shows real boundaries and known gaps in the environment tab", () => {
    render(
      <SettingsDialog
        open
        tab="system"
        providers={providersFixture}
        system={systemFixture}
        onClose={vi.fn()}
        onTabChange={vi.fn()}
        onProvidersChanged={vi.fn(async () => undefined)}
      />,
    );
    expect(screen.getByText("边界与运行环境")).toBeInTheDocument();
    expect(screen.getByText("硬性禁止（审批也不可绕过）")).toBeInTheDocument();
    expect(screen.getByText("支付、交易与资金转移")).toBeInTheDocument();
    expect(screen.getByText("已知缺口（0.1 基础预览）")).toBeInTheDocument();
    expect(screen.getByText(/尚无移动端原生 App/)).toBeInTheDocument();
  });
});

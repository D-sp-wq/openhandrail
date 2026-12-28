import { act, render, screen, waitFor } from "@testing-library/react";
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
    expect(screen.getByText(/图像输入：/)).toBeInTheDocument();
    expect(screen.getByText(/适配器待实测/)).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.getByText(/当前凭据后端仅支持服务进程内存/)).toBeInTheDocument();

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

  it("offers opt-in system credential storage only when the backend supports it", async () => {
    const user = userEvent.setup();
    const configure = vi.spyOn(api, "configureProvider").mockResolvedValue({
      ...providersFixture[1],
      config: {
        model: "gpt-test",
        base_url: "https://api.openai.com/v1",
        has_api_key: true,
        key_source: "keyring",
        configured: true,
      },
    });
    const persistentSystem = {
      ...systemFixture,
      credential_vault: {
        backend: "windows-credential-manager",
        label: "Windows 凭据管理器",
        default: "session-memory",
        persistent_keyring_enabled: true,
        remember_key_supported: true,
        note: "已检测到 Windows 凭据管理器：显式启用“记住密钥”才会保存。",
      },
    };
    render(
      <SettingsDialog
        open
        tab="providers"
        initialProviderId="openai"
        providers={providersFixture}
        system={persistentSystem}
        onClose={vi.fn()}
        onTabChange={vi.fn()}
        onProvidersChanged={vi.fn(async () => undefined)}
      />,
    );

    const modelInput = screen.getByLabelText(/模型 ID/);
    modelInput.focus();
    await new Promise((resolve) => setTimeout(resolve, 35));
    expect(modelInput).toHaveFocus();

    const checkbox = screen.getByRole("checkbox", { name: /记住密钥到 Windows 凭据管理器/ });
    expect(checkbox).not.toBeChecked();
    await user.type(modelInput, "gpt-test");
    await user.type(screen.getByLabelText(/API Key/), "sk-ui-secret-5678");
    await user.click(checkbox);
    await user.click(screen.getByRole("button", { name: /保存配置/ }));

    await waitFor(() => expect(configure).toHaveBeenCalledTimes(1));
    expect(configure).toHaveBeenCalledWith("openai", {
      model: "gpt-test",
      base_url: "https://api.openai.com/v1",
      api_key: "sk-ui-secret-5678",
      remember_key: true,
    });
    expect(await screen.findByText("已保存，密钥已交给 Windows 凭据管理器，重启服务后仍可用。")).toBeInTheDocument();
    expect(screen.queryByDisplayValue("sk-ui-secret-5678")).not.toBeInTheDocument();
    expect(checkbox).not.toBeChecked();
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
    expect(screen.queryByText(/已知缺口/)).not.toBeInTheDocument();
    expect(screen.getByText(/主屏连续画面关闭/)).toBeInTheDocument();
    expect(screen.getByText(/跨重启保存：不可用（仅进程内存）/)).toBeInTheDocument();
  });

  it("shows the authorized apps for new-window input", () => {
    const inputSystem = {
      ...systemFixture,
      input_control: { ...systemFixture.input_control, enabled: true, real_desktop_input: true, allowed_apps: ["notepad"] },
    };
    render(
      <SettingsDialog
        open
        tab="system"
        providers={providersFixture}
        system={inputSystem}
        onClose={vi.fn()}
        onTabChange={vi.fn()}
        onProvidersChanged={vi.fn(async () => undefined)}
      />,
    );
    expect(screen.getByText(/已授权启动并复核新窗口的应用有 notepad/)).toBeInTheDocument();
  });

  it("shows the global emergency-stop hotkey as reported by the server", () => {
    const hotkeySystem = {
      ...systemFixture,
      emergency_stop: {
        ...systemFixture.emergency_stop,
        enabled: true,
        hotkey: "ctrl+alt+shift+escape",
        hotkey_label: "Ctrl+Alt+Shift+Escape",
      },
    };
    const { unmount } = render(
      <SettingsDialog
        open
        tab="system"
        providers={providersFixture}
        system={hotkeySystem}
        onClose={vi.fn()}
        onTabChange={vi.fn()}
        onProvidersChanged={vi.fn(async () => undefined)}
      />,
    );
    expect(screen.getByText(/已启用（Ctrl\+Alt\+Shift\+Escape）/)).toBeInTheDocument();
    unmount();

    const failedSystem = {
      ...systemFixture,
      emergency_stop: {
        ...systemFixture.emergency_stop,
        enabled: false,
        error_code: "HOTKEY_ALREADY_REGISTERED",
        error_message: "该组合键已被其他程序注册占用（Win32 1409）；未注册全局热键，仍可从控制台停止任务。",
      },
    };
    render(
      <SettingsDialog
        open
        tab="system"
        providers={providersFixture}
        system={failedSystem}
        onClose={vi.fn()}
        onTabChange={vi.fn()}
        onProvidersChanged={vi.fn(async () => undefined)}
      />,
    );
    expect(screen.getByText(/未启用（该组合键已被其他程序注册占用/)).toBeInTheDocument();
  });
  it("shows the global summon hotkey as reported by the server", () => {
    const summonSystem = {
      ...systemFixture,
      summon_hotkey: {
        ...systemFixture.summon_hotkey,
        enabled: true,
        hotkey: "ctrl+alt+space",
        hotkey_label: "Ctrl+Alt+Space",
      },
    };
    render(
      <SettingsDialog
        open
        tab="system"
        providers={providersFixture}
        system={summonSystem}
        onClose={vi.fn()}
        onTabChange={vi.fn()}
        onProvidersChanged={vi.fn(async () => undefined)}
      />,
    );
    expect(screen.getByText(/已启用（Ctrl\+Alt\+Space）/)).toBeInTheDocument();
    expect(screen.getByText(/按下仅打开本机控制台悬浮模式/)).toBeInTheDocument();
  });
});

it("separates connection results from adapter coverage and invalidates edited settings", async () => {
  const user = userEvent.setup();
  const probe = vi.spyOn(api, "testProvider")
    .mockResolvedValueOnce({ ok: true, provider_id: "openai", message: "OK" })
    .mockResolvedValueOnce({ ok: false, provider_id: "openai", message: "拒绝连接" });
  try {
    render(<SettingsDialog open tab="providers" initialProviderId="openai"
      providers={providersFixture} system={systemFixture} onClose={vi.fn()}
      onTabChange={vi.fn()} onProvidersChanged={vi.fn(async () => undefined)} />);
    const input = screen.getByLabelText(/模型 ID/);
    await user.type(input, "model");
    await user.click(screen.getByRole("button", { name: /测试连接/ }));
    expect(screen.getByText("连接：连接成功")).toBeInTheDocument();
    await user.type(input, "2");
    expect(screen.getByText("连接：尚未测试")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /测试连接/ }));
    expect(screen.getByText("连接：连接失败")).toBeInTheDocument();
  } finally {
    probe.mockRestore();
  }
});

it("ignores a previous connection probe after reopening settings", async () => {
  const user = userEvent.setup();
  type Result = Awaited<ReturnType<typeof api.testProvider>>;
  const pending: Array<(result: Result) => void> = [];
  const mock = vi.spyOn(api, "testProvider").mockImplementation(() => new Promise<Result>(resolve => pending.push(resolve)));
  const dialog = (open: boolean) => <SettingsDialog open={open} tab="providers" initialProviderId="openai"
    providers={providersFixture} system={systemFixture} onClose={vi.fn()}
    onTabChange={vi.fn()} onProvidersChanged={vi.fn(async () => undefined)} />;
  const start = async () => {
    await user.type(screen.getByLabelText(/模型 ID/), "model");
    await user.click(screen.getByRole("button", { name: /测试连接/ }));
  };
  try {
    const view = render(dialog(true));
    await start();
    view.rerender(dialog(false));
    view.rerender(dialog(true));
    await start();
    await act(async () => pending[0]({ ok: false, provider_id: "openai", message: "过期响应" }));
    expect(screen.queryByText("过期响应")).toBeNull();
    expect(screen.getByRole("button", { name: /测试中/ })).toBeDisabled();
    await act(async () => pending[1]({ ok: true, provider_id: "openai", message: "OK" }));
    expect(screen.getByText("连接：连接成功")).toBeInTheDocument();
  } finally { mock.mockRestore(); }
});

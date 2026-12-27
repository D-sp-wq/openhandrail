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
    expect(screen.getByText("图像输入").closest("div")).toHaveTextContent("已实现");
    expect(screen.getAllByText("未实现").length).toBeGreaterThanOrEqual(2);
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
    expect(screen.getByText(/只有勾选并保存后，密钥才会交给系统凭据库/)).toBeInTheDocument();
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
    expect(screen.getByText("已知缺口（基础预览）")).toBeInTheDocument();
    expect(screen.getByText(/手机伴侣支持局域网和自托管公网中继/)).toBeInTheDocument();
    expect(screen.getByText(/主屏连续画面关闭/)).toBeInTheDocument();
    expect(screen.getByText(/跨重启保存：不可用（仅进程内存）/)).toBeInTheDocument();
    expect(screen.getByText("可用（preview，仅读取前台窗口控件树）")).toBeInTheDocument();
    expect(screen.getByText(/当前驱动未启用（handrail serve --driver windows-uia 显式选择）/)).toBeInTheDocument();
    expect(screen.getByText("可用（preview，仅当前前台窗口）")).toBeInTheDocument();
    expect(
      screen.getByText(/当前驱动未启用（handrail serve --driver windows-input 显式选择，默认关闭）/),
    ).toBeInTheDocument();
  });

  it("marks the read-only UIA observer as enabled when it is the active driver", () => {
    const uiaSystem = {
      ...systemFixture,
      uia_observer: { ...systemFixture.uia_observer, enabled: true },
    };
    render(
      <SettingsDialog
        open
        tab="system"
        providers={providersFixture}
        system={uiaSystem}
        onClose={vi.fn()}
        onTabChange={vi.fn()}
        onProvidersChanged={vi.fn(async () => undefined)}
      />,
    );
    expect(screen.getByText(/当前驱动已启用/)).toBeInTheDocument();
  });

  it("marks the controlled input preview as enabled only when windows-input is the active driver", () => {
    const inputSystem = {
      ...systemFixture,
      input_control: { ...systemFixture.input_control, enabled: true, real_desktop_input: true, allowed_apps: ["notepad"] },
      uia_observer: { ...systemFixture.uia_observer, enabled: true },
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
    expect(screen.getByText(/已启用（真实键鼠输入开启，每步前后复核目标/)).toBeInTheDocument();
    expect(screen.getByText(/已授权启动并复核新窗口的应用有 notepad/)).toBeInTheDocument();
  });

  it("labels the value-pattern readback verification of the input driver", () => {
    const inputSystem = {
      ...systemFixture,
      driver: { ...systemFixture.driver, id: "windows-input", verification: "value_pattern" },
      input_control: { ...systemFixture.input_control, enabled: true, real_desktop_input: true },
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
    expect(screen.getByText("校验：ValuePattern 文本读回（仅 type_text）")).toBeInTheDocument();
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

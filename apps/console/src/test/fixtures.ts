import type { PlanStep, ProviderInfo, SystemInfo, Task, TaskEvent } from "../types";

export const systemFixture: SystemInfo = {
  name: "OpenHandrail",
  version: "0.3.0a4",
  runtime: "python",
  python: "3.12.6",
  platform: "windows",
  platform_detail: "test-platform",
  driver: {
    id: "sandbox",
    display_name: "确定性沙盒 (Demo Sandbox)",
    platform: "cross-platform",
    description: "内置五个模拟应用，可完整观察动作与状态变化；不会读取或控制真实桌面。",
    real_input: false,
    perception: ["active_app", "element_tree", "state_snapshot"],
    actions: ["open_app", "click_element", "type_text", "press_key", "scroll", "wait"],
    verification: "semantic",
    experimental: false,
  },
  native_probe: {
    windows_supported: true,
    real_desktop_input: false,
    status: "preview",
  },
  uia_observer: {
    supported: true,
    enabled: false,
    real_desktop_input: false,
    status: "preview",
  },
  input_control: {
    supported: true,
    enabled: false,
    real_desktop_input: false,
    status: "preview",
    actions: ["click_element", "type_text", "press_key", "scroll", "wait"],
    result_contract: {},
  },
  safety: {
    version: "2026.12.1",
    default_action: "deny_unknown_actions",
    hard_block_rules: [
      "hard_block.financial",
      "hard_block.irreversible_delete",
      "hard_block.credentials",
    ],
    approval_rules: ["approval.external_side_effect", "approval.terminal_submit"],
    risk_levels: ["read_only", "reversible_write", "external_side_effect", "irreversible"],
    notes: "风险由服务端重新计算。",
  },
  storage: {
    backend: "sqlite",
    screenshots_persisted: false,
    keys_persisted_in_db: false,
  },
  credential_vault: {
    backend: "session-memory",
    label: "当前服务进程内存",
    default: "session-memory",
    persistent_keyring_enabled: false,
    remember_key_supported: false,
    note: "当前凭据后端仅支持服务进程内存，重启后需重新输入密钥；Windows 上运行 handrail serve 时会自动检测 Windows 凭据管理器，macOS/Linux 持久化仍在路线图中。",
  },
  limits: {
    max_goal_length: 2000,
    max_plan_steps: 8,
    max_active_tasks: 16,
    approval_ttl_seconds: 120,
  },
  boundary: "local-loopback-only",
  remote_pairing: "planned",
};

export const providersFixture: ProviderInfo[] = [
  {
    id: "demo",
    display_name: "演示 Provider (确定性沙盒)",
    adapter: "scripted-v1",
    description: "内置脚本驱动，无需 API Key。",
    requires_api_key: false,
    supports_image_input: false,
    supports_structured_plan: true,
    supports_streaming: false,
    local_capable: true,
    default_base_url: "",
    default_model: "scripted-sandbox-v1",
    live_validated: true,
    notes: "用于本地演示和自动化测试，不代表真实模型能力。",
    config: {
      model: "scripted-sandbox-v1",
      base_url: "",
      has_api_key: false,
      key_source: "none",
      configured: true,
    },
  },
  {
    id: "openai",
    display_name: "OpenAI",
    adapter: "openai-compatible",
    description: "OpenAI Chat Completions 兼容适配器。",
    requires_api_key: true,
    supports_image_input: false,
    supports_structured_plan: true,
    supports_streaming: false,
    local_capable: false,
    default_base_url: "https://api.openai.com/v1",
    default_model: "",
    live_validated: false,
    notes: "真实账号连通性需自备 Key 验证。",
    config: {
      model: "",
      base_url: "https://api.openai.com/v1",
      has_api_key: false,
      key_source: "none",
      configured: false,
    },
  },
];

export function makeStep(overrides: Partial<PlanStep> = {}): PlanStep {
  return {
    index: 0,
    title: "打开计算器",
    action: { type: "open_app", app: "calculator" },
    action_summary: "打开 calculator",
    risk: "read_only",
    decision: "allow",
    rule_id: "base.open_app",
    reasons: ["动作在允许清单内，且未命中审批或禁止规则。"],
    state: "done",
    verification: "verified",
    result_summary: "已打开计算器。",
    error_code: null,
    executed_at: "2026-12-26T10:00:01.000Z",
    approval: null,
    ...overrides,
  };
}

export function makeTask(overrides: Partial<Task> = {}): Task {
  return {
    id: "task_0123456789abcdef",
    goal: "用计算器计算 12 × 7",
    mode: "act",
    provider_id: "demo",
    provider_label: "演示 Provider (确定性沙盒)",
    provider_model: "scripted-sandbox-v1",
    driver_id: "sandbox",
    status: "completed",
    version: 12,
    created_at: "2026-12-26T10:00:00.000Z",
    updated_at: "2026-12-26T10:00:02.000Z",
    verification: "verified",
    summary: "在沙盒计算器中依次点击 12 × 7 =。",
    plan_summary: "在沙盒计算器中依次点击 12 × 7 =。",
    current_step: 1,
    total_steps: 1,
    plan: [makeStep()],
    pending_approval: null,
    error_code: null,
    error_message: null,
    result_summary: "在沙盒计算器中依次点击 12 × 7 =。",
    ...overrides,
  };
}

export function makeEvents(taskId: string): TaskEvent[] {
  return [
    {
      seq: 1,
      type: "task.created",
      timestamp: "2026-12-26T10:00:00.000Z",
      payload: { mode: "act", provider_id: "demo", goal_preview: taskId },
    },
    {
      seq: 2,
      type: "plan.created",
      timestamp: "2026-12-26T10:00:00.200Z",
      payload: { summary: "计划摘要", step_count: 1 },
    },
    {
      seq: 3,
      type: "task.completed",
      timestamp: "2026-12-26T10:00:02.000Z",
      payload: { verification: "verified", result_summary: "完成并验证。" },
    },
  ];
}

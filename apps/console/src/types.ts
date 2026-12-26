export type RiskLevel =
  | "read_only"
  | "reversible_write"
  | "external_side_effect"
  | "irreversible";

export type PolicyDecision = "allow" | "require_approval" | "prohibit";
export type ExecutionMode = "act" | "dry_run" | "guide";
export type TaskStatus =
  | "queued"
  | "planning"
  | "running"
  | "waiting_approval"
  | "paused"
  | "completed"
  | "failed"
  | "stopped";
export type VerificationStatus =
  | "verified"
  | "unverified"
  | "dry_run"
  | "guide_only"
  | "not_applicable";
export type StepState =
  | "pending"
  | "planned"
  | "running"
  | "waiting_approval"
  | "approved_once"
  | "done"
  | "failed"
  | "rejected"
  | "guide";

export interface Action {
  type: string;
  app?: string;
  element_id?: string;
  text?: string;
  key?: string;
  direction?: string;
  amount?: number;
  label?: string;
}

export interface PlanStep {
  index: number;
  title: string;
  action: Action;
  action_summary: string;
  risk: RiskLevel;
  decision: PolicyDecision;
  rule_id: string;
  reasons: string[];
  state: StepState;
  verification: VerificationStatus;
  result_summary: string;
  error_code: string | null;
  executed_at: string | null;
  approval: {
    action_hash: string;
    requested_at?: string;
    expires_at?: string;
    approved_at?: string;
    consumed?: boolean;
    consumed_at?: string;
  } | null;
}

export interface PendingApproval {
  step_seq: number;
  title: string;
  action: Action;
  action_summary: string;
  action_hash: string;
  risk: RiskLevel;
  rule_id: string;
  reasons: string[];
  requested_at: string;
  expires_at: string;
}

export interface Task {
  id: string;
  goal: string;
  mode: ExecutionMode;
  provider_id: string;
  provider_label: string;
  provider_model: string;
  driver_id: string;
  status: TaskStatus;
  version: number;
  created_at: string;
  updated_at: string;
  verification: VerificationStatus;
  summary: string;
  plan_summary: string;
  current_step: number;
  total_steps: number;
  plan: PlanStep[];
  pending_approval: PendingApproval | null;
  error_code: string | null;
  error_message: string | null;
  result_summary: string;
}

export type TaskSummary = Pick<
  Task,
  | "id"
  | "goal"
  | "mode"
  | "provider_id"
  | "provider_label"
  | "status"
  | "version"
  | "verification"
  | "created_at"
  | "updated_at"
  | "current_step"
  | "total_steps"
  | "error_code"
  | "result_summary"
>;

export interface TaskEvent {
  seq: number;
  type: string;
  timestamp: string;
  payload: Record<string, unknown>;
}

export interface DriverCapabilities {
  id: string;
  display_name: string;
  platform: string;
  description: string;
  real_input: boolean;
  perception: string[];
  actions: string[];
  verification: string;
  experimental: boolean;
}

export interface SystemInfo {
  name: string;
  version: string;
  runtime: string;
  python: string;
  platform: string;
  platform_detail: string;
  driver: DriverCapabilities;
  native_probe: {
    windows_supported: boolean;
    real_desktop_input: boolean;
    status: string;
  };
  uia_observer: {
    supported: boolean;
    enabled: boolean;
    real_desktop_input: boolean;
    status: string;
  };
  input_control: {
    supported: boolean;
    enabled: boolean;
    real_desktop_input: boolean;
    status: string;
    actions: string[];
    result_contract: Record<string, string[]>;
  };
  safety: {
    version: string;
    default_action: string;
    hard_block_rules: string[];
    approval_rules: string[];
    risk_levels: string[];
    notes: string;
  };
  storage: {
    backend: string;
    screenshots_persisted: boolean;
    keys_persisted_in_db: boolean;
  };
  credential_vault: {
    backend: string;
    label: string;
    default: string;
    persistent_keyring_enabled: boolean;
    remember_key_supported: boolean;
    note: string;
  };
  limits: {
    max_goal_length: number;
    max_plan_steps: number;
    max_active_tasks: number;
    approval_ttl_seconds: number;
  };
  boundary: string;
  remote_pairing: string;
}

export interface ProviderCapabilities {
  id: string;
  display_name: string;
  adapter: string;
  description: string;
  requires_api_key: boolean;
  supports_image_input: boolean;
  supports_structured_plan: boolean;
  supports_streaming: boolean;
  local_capable: boolean;
  default_base_url: string;
  default_model: string;
  live_validated: boolean;
  notes: string;
}

export interface ProviderInfo extends ProviderCapabilities {
  config: {
    model: string;
    base_url: string;
    has_api_key: boolean;
    key_source: "none" | "session" | "keyring";
    configured: boolean;
  };
}

export interface TaskEventsResponse {
  events: TaskEvent[];
  next_cursor: number;
}

export interface ErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
    details?: Record<string, unknown>;
  };
  request_id?: string;
}

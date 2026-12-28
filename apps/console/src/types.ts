import type { TaskEvent } from "../../../packages/shared-contracts/task";
export * from "../../../packages/shared-contracts/task";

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

export type MaskMode = "allow" | "mask_all" | "deny";

export interface PrivacyMaskRule { pattern: string; mode: MaskMode; }

export interface PrivacyMaskInfo {
  schema: string;
  source: string;
  rules: PrivacyMaskRule[];
  rule_count: number;
  suggestions: Array<PrivacyMaskRule & { category: string; reason: string; applied: boolean }>;
  note: string;
}

export interface VoiceInfo {
  schema: string;
  enabled: boolean;
  state: "disabled" | "engine_unavailable" | "ready";
  engine: string;
  language: string;
  engine_available: boolean;
  tier: string;
  tiers: Array<{ id: string; label: string; approx_size: string; languages: string; latency: string; licence_note: string }>;
  network: string;
  audio_persisted: boolean;
  streaming?: boolean;
  hint: string;
}

export interface BrowserDomInfo {
  schema: string;
  enabled: boolean;
  read_only: boolean;
  note: string;
}

export interface WatchInfo {
  schema: string;
  enabled: boolean;
  state: "idle" | "watching" | "finished";
  spec: {
    success_terms: string[]; failure_terms: string[];
    timeout_seconds: number; min_interval_seconds: number;
    max_interval_seconds: number; diff_threshold: number; allow_initial: boolean;
  } | null;
  started_at: string | null;
  last_result: {
    status: string; kind: string | null; term: string | null; app: string;
    frames_sampled: number; frames_changed: number; ocr_reads: number;
    masked_skips: number; executed_action: boolean; frames_persisted: boolean;
  } | null;
  source_available: boolean;
  frames_persisted: boolean;
  executes_on_hit: boolean;
  note: string;
}

export interface VisionInputInfo {
  supported: boolean;
  enabled: boolean;
  capture_apps: string[];
  providers_with_image_input: string[];
  frames_persisted: boolean;
  limits: {
    max_frame_edge: number;
    max_frame_bytes: number;
    max_frames_per_task: number;
    max_request_bytes: number;
  };
  note: string;
}

export interface SystemInfo {
  watch?: WatchInfo;
  privacy_mask?: PrivacyMaskInfo;
  voice?: VoiceInfo;
  browser_dom?: BrowserDomInfo;
  vision?: { apps: string[]; mask_count: number; ocr_context: boolean; vision_input?: boolean; frames_persisted?: boolean } | null;
  vision_input?: VisionInputInfo;
  allowed_apps?: string[];
  capsule_vision?: boolean;
  capsule_windows?: string[];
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
    allowed_apps?: string[];
    supported: boolean;
    enabled: boolean;
    real_desktop_input: boolean;
    status: string;
    actions: string[];
    result_contract: Record<string, string[]>;
  };
  emergency_stop: {
    supported: boolean;
    enabled: boolean;
    hotkey: string | null;
    hotkey_label: string | null;
    default_hotkey: string;
    trigger_count: number;
    last_triggered_at: string | null;
    last_emergency_stop_at: string | null;
    emergency_stop_count: number;
    error_code: string | null;
    error_message: string | null;
  };
  summon_hotkey: {
    supported: boolean;
    enabled: boolean;
    hotkey: string | null;
    hotkey_label: string | null;
    default_hotkey: string;
    trigger_count: number;
    last_triggered_at: string | null;
    error_code: string | null;
    error_message: string | null;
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
  remote_transport?: "lan" | "relay";
  stream_enabled?: boolean;
  local_dictation?: boolean;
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
    revision?: number;
    endpoint_id?: string;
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

export interface ApprovalPreview {
  target_rect?: { x: number; y: number; width: number; height: number } | null;
  task_id: string;
  step_seq: number;
  action_hash: string;
  x: number | null;
  y: number | null;
  label?: string | null;
  mime: string;
  width: number;
  height: number;
  jpeg: string;
  frames_persisted: boolean;
  note?: string;
}

export interface ErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
    details?: Record<string, unknown>;
  };
  request_id?: string;
}
export interface OverlayAnnotation {
  element_id: string;
  index_or_grid: string;
  bbox: number[];
  source: string;
  confidence: number;
  uncertain: boolean;
}

export interface OverlayAnnotationsResponse {
  schema: string;
  read_only: boolean;
  injected: boolean;
  captured?: boolean;
  app: string;
  mode: "numbered" | "grid";
  annotations: OverlayAnnotation[];
  count: number;
  uncertain_count: number;
  confidence_threshold: number;
  note: string;
}

export interface PointAndSpeakCandidate {
  element_id: string;
  label: string;
  confidence: number;
  bbox: number[];
  signals: string[];
}

export interface PointAndSpeakResponse {
  schema: string;
  read_only: boolean;
  injected: boolean;
  auto_executed: boolean;
  requires_confirmation: boolean;
  app: string;
  region: unknown;
  utterance: string;
  candidates: PointAndSpeakCandidate[];
  note: string;
}

export interface PairingQR {
  version: 1;
  origin: string;
  instance: string;
  ticket: string;
  desktop: string;
  platform: string;
  fingerprint: string;
  expires_at: number;
}

export interface Device {
  id: string;
  name: string;
  fingerprint: string;
  expires_at: number;
  last_seen: number;
  online: boolean;
  scopes: string[];
}

export interface DeviceList {
  stream_enabled?: boolean;
  stream_owner?: string | null;
  desktop_apps?: string[];
  preview_apps?: string[];
  origin: string;
  online: boolean;
  devices: Device[];
  pairing: boolean;
}

export interface WindowFrame {
  app: string;
  width: number;
  height: number;
  mask_count: number;
  jpeg: string;
  status: "ok" | "disabled" | "empty" | "unavailable" | "masked";
  text: string;
}

export type Target = "sandbox" | "desktop";

export type DesktopFrame = { seq: number; jpeg?: string; width?: number; height?: number };

/** Keep captured text inside one literal, never append a second command. */
export function notepadDraft(frame?: WindowFrame): string {
  if (frame?.status !== "ok") return "";
  const text = frame.text.replace(/\s+/g, " ").trim();
  const goal = "打开记事本并输入“" + text + "”";
  if (!text || goal.length > 2000 || /[”」\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/u.test(text)) return "";
  return goal;
}

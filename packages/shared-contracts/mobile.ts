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
  origin: string;
  online: boolean;
  devices: Device[];
  pairing: boolean;
}

import { fetch } from "expo/fetch";
import { getRandomBytes } from "expo-crypto";
import { ed25519 } from "@noble/curves/ed25519";
import { bytesToHex, hexToBytes, utf8ToBytes } from "@noble/hashes/utils";
import type { Transport } from "../../packages/mobile-api-client";

export const transport: Transport = {
  random: size => bytesToHex(getRandomBytes(size)),
  publicKey: seed => bytesToHex(ed25519.getPublicKey(hexToBytes(seed))),
  sign: (text, seed) => bytesToHex(ed25519.sign(utf8ToBytes(text), hexToBytes(seed))),
  async post(url, body, headers) {
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 12000);
    try {
      const result = await fetch(url, { method: "POST", body, headers, redirect: "error", signal: abort.signal });
      const data = await result.json();
      return { ok: result.ok, json: async () => data };
    } finally {
      clearTimeout(timer);
    }
  },
};

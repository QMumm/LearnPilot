import { ApiError } from "../api/client";

// Keep only an opaque fingerprint and ID in this tab while the outcome is uncertain.
const pending = new Map<string, string>();
const prefix = "learnpilot.generation.";

export function clearPendingGenerations() {
  pending.clear();
  try {
    for (let index = sessionStorage.length - 1; index >= 0; index--) {
      const key = sessionStorage.key(index);
      if (key?.startsWith(prefix)) sessionStorage.removeItem(key);
    }
  } catch { /* No session storage. */ }
}

export async function createOnce<P extends { subject_id: string }, T>(
  kind: "exam" | "training", payload: P, send: (data: P & { request_id: string }) => Promise<T>,
): Promise<T> {
  const body = JSON.stringify(payload);
  const hex = (bytes: Uint8Array) => Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  const digest = crypto.subtle ? hex(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body)))) : null;
  const key = prefix + kind + "." + (digest ?? body);
  let id = pending.get(key);
  if (digest && !id) {
    try { id = sessionStorage.getItem(key) ?? undefined; } catch { /* In-memory fallback. */ }
  }
  if (!id || !/^[0-9a-f]{32}$/.test(id)) id = hex(crypto.getRandomValues(new Uint8Array(16)));
  pending.set(key, id);
  if (digest) {
    try { sessionStorage.setItem(key, id); } catch { /* The page retains the ID. */ }
  }
  const clear = () => {
    if (pending.get(key) === id) pending.delete(key);
    if (digest) {
      try { if (sessionStorage.getItem(key) === id) sessionStorage.removeItem(key); } catch { /* Storage disabled. */ }
    }
  };
  try {
    const result = await send({ ...payload, request_id: id });
    clear();
    return result;
  } catch (error) {
    if (error instanceof ApiError && [400, 404, 409, 422, 429].includes(error.status)) clear();
    throw error;
  }
}

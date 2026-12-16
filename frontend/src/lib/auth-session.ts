import { clearAnswerSaveQueues } from "./answer-autosave";
import { clearPendingGenerations } from "./generation-request";

export const AUTH_IDENTITY_KEY = "learnpilot.authUser";
export const AUTH_EPOCH_KEY = "learnpilot.authEpoch";
export const AUTH_CHANNEL = "learnpilot.auth";

export function clearPrivateBrowserState() {
  clearAnswerSaveQueues();
  clearPendingGenerations();
  try {
    const privateKeys = Array.from({ length: window.localStorage.length }, (_, index) => window.localStorage.key(index))
      .filter((key): key is string => key !== null && (
        key.startsWith("learnpilot.answerDrafts.") || key.startsWith("learnpilot.flagged.") ||
        key === "learnpilot.activeSubject" || key === AUTH_IDENTITY_KEY
      ));
    for (const key of privateKeys) window.localStorage.removeItem(key);
  } catch { /* When storage is disabled, no browser drafts can be read either. */ }
}

export function rememberIdentity(id: string) {
  try {
    if (window.localStorage.getItem(AUTH_IDENTITY_KEY) !== id) clearPrivateBrowserState();
    window.localStorage.setItem(AUTH_IDENTITY_KEY, id);
  } catch { /* Session checks still work without persistent browser storage. */ }
}

export function publishAuthChange() {
  try { window.localStorage.setItem(AUTH_EPOCH_KEY, crypto.randomUUID()); } catch { /* BroadcastChannel is a fallback. */ }
  if (typeof BroadcastChannel !== "undefined") {
    const channel = new BroadcastChannel(AUTH_CHANNEL);
    channel.postMessage("changed");
    channel.close();
  }
}

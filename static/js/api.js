import { $, editorDialog, flashError } from "./ui.js";
import { selectedId, editing, connected, group, shownPlaylist } from "./state.js";

let apply, setConnected;

export function connectApi(onState, onConnection) {
  apply = onState;
  setConnected = onConnection;
}

export let busy = false;

export let requestVersion = 0;

const sceneCache = new Map(); // leader id -> Promise<scenes[]>

/* ---------- API ---------- */
export async function api(path, body, signal = AbortSignal.timeout(60000), headers = {}) {
  const binary = body instanceof Blob;
  const res = await fetch(path, body === undefined ? { signal, headers } : {
    method: "POST",
    headers: { "Content-Type": binary ? "application/octet-stream" : "application/json" },
    body: binary ? body : JSON.stringify(body), signal,
  });
  const json = await res.json();
  if (!res.ok) throw new Error(json.error || `Request failed (${res.status})`);
  return json;
}

export async function act(path, body, { onError = flashError } = {}) {
  if (!connected || busy) {
    onError(connected ? "Wait for the current request to finish." : "Disconnected. Try again when the app reconnects.");
    return null;
  }
  busy = true;
  requestVersion++;
  const savingPlaylist = !!body.playlist_edit;
  const focus = document.activeElement;
  if (savingPlaylist) $(".playlist").inert = editorDialog.inert = true;
  try {
    const result = await api(path, body);
    apply(result);
    return result;
  } catch (err) {
    if (err instanceof TypeError || err.name === "TimeoutError") setConnected(false);
    onError(err.message);
    return null;
  } finally {
    busy = false;
    if (savingPlaylist) {
      $(".playlist").inert = editorDialog.inert = false;
      if (focus.isConnected && document.activeElement === document.body) focus.focus({ preventScroll: true });
    }
  }
}

export const groupPath = (suffix = "") => `/api/groups/${encodeURIComponent(selectedId)}${suffix}`;
export const command = (action, extra = {}) => act(groupPath("/command"), { action, ...extra });
export const updateGroup = (body, options) => act(groupPath(), { revision: editing?.revision ?? group().revision, ...body }, options);
export const savePlaylist = (edit) => updateGroup({ playlist_id: shownPlaylist().id, playlist_edit: edit });

export function scenesFor(leaderId) {
  if (!sceneCache.has(leaderId)) {
    const p = api(`/api/scenes?device=${encodeURIComponent(leaderId)}`).then((r) => r.scenes);
    p.catch(() => sceneCache.delete(leaderId));
    sceneCache.set(leaderId, p);
  }
  return sceneCache.get(leaderId);
}

export async function analyzeClip(file, signal, saveAs) {
  const query = saveAs ? `?save=${encodeURIComponent(saveAs)}&ext=${file.name.split(".").pop()}` : "";
  return api(`/api/animation/analyze${query}`, file, signal);
}

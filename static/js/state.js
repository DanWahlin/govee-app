export let data = null;
export let receivedAt = 0;
export let selectedId = decodeURIComponent(location.hash.slice(1)) || null;
export let editing = null;

export let connected = false;

export const group = () => data && data.groups.find((g) => g.id === selectedId);

export function setSelection(id) { selectedId = id; }
export function setEditing(draft) { editing = draft; }
export function setOnline(online) { connected = online; }
export function setSnapshot(next) {
  if (next.version && next.version === data?.version && !next.devices) {
    const previous = new Map(data.groups.map((g) => [g.id, g]));
    data = { ...data, ...next, groups: next.groups.map((g) => ({ ...previous.get(g.id), ...g })) };
  } else {
    data = next;
  }
  receivedAt = performance.now();
}

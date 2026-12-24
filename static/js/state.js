export let data = null;
export let receivedAt = 0;
export let selectedId = decodeURIComponent(location.hash.slice(1)) || null;
export let editing = null;

export let connected = false;

export const group = () => data && data.groups.find((g) => g.id === selectedId);

let viewedPlaylistId = null; // null = the playlist in use

export function setSelection(id) {
  selectedId = id;
  viewedPlaylistId = null;
}
export const viewPlaylist = (id) => { viewedPlaylistId = id; };

// Until the server restarts after an update, a group can have only one playlist.
export const playlistsOf = (g) => (g.playlists ?? [{ id: g.playlist_id, name: "Main" }]).map((p) => {
  const active = p.id === g.playlist_id;
  return { ...p, active, items: active ? g.playlist : p.playlist };
});

export function shownPlaylist(g = group()) {
  const playlists = playlistsOf(g);
  return playlists.find((p) => p.id === viewedPlaylistId) ?? playlists.find((p) => p.active);
}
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

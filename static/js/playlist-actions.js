import { feedback } from "./ui.js";
import { selectedId, group } from "./state.js";
import { savePlaylist } from "./api.js";

export async function moveScene(from, to) {
  const g = group();
  if (from === to || to < 0 || to >= g.playlist.length) return false;
  const item = g.playlist[from];
  if (!await savePlaylist({ op: "move", id: item.id, to }) || selectedId !== g.id) return false;
  feedback(`${item.name} moved to ${to + 1} of ${g.playlist.length}.`);
  return true;
}

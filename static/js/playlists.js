import { $, feedback } from "./ui.js";
import { group, playlistsOf, shownPlaylist, viewPlaylist } from "./state.js";
import { updateGroup } from "./api.js";
import { renderPlaylist } from "./playlist.js";

const YEAR = 2024; // a leap year, so that February 29 is available
const dateText = (day) => new Date(`${YEAR}-${day}T00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });

export function renderPlaylistPicker(g) {
  const playlists = playlistsOf(g);
  const { id, name, active, items, start, end } = shownPlaylist(g);
  const picker = $("#playlist-select");
  const key = JSON.stringify(playlists.map((p) => [p.id, p.name, p.active]));
  if (picker.dataset.key !== key) {
    picker.dataset.key = key;
    picker.replaceChildren(...playlists.map((p) => new Option(p.active && playlists.length > 1 ? `${p.name} (in use)` : p.name, p.id)));
  }
  picker.value = id;
  picker.hidden = playlists.length < 2;
  $("#playlist-use").textContent = [playlists.length > 1 && (active ? "In use" : "Not in use"),
    start && `${dateText(start)} to ${dateText(end)} each year`].filter(Boolean).map((text) => `· ${text}`).join(" ");
  const use = $("#btn-use-playlist");
  use.hidden = active;
  use.disabled = !items.some((item) => item.enabled);
  use.title = use.disabled ? "Add or turn on a scene first" : `Change the show to ${name}`;
}

function show(id) {
  const g = group();
  viewPlaylist(id === g.playlist_id ? null : id);
  renderPlaylistPicker(g);
  renderPlaylist(g);
}

$("#playlist-select").addEventListener("change", (e) => show(e.target.value));
$("#btn-use-playlist").addEventListener("click", async () => {
  const { id, name } = shownPlaylist();
  if (!await updateGroup({ playlists_edit: { op: "use", id } })) return;
  show(id);
  feedback(`${name} is in use.`);
});

/* ---------- playlist dialog ---------- */
const dialog = $("#playlist-dialog");
let edited = null; // null = a new playlist
let revision = null;

const months = Array.from({ length: 12 }, (_, i) => new Date(YEAR, i, 1).toLocaleDateString(undefined, { month: "long" }));
const twoDigits = (n) => String(n).padStart(2, "0");
const dateField = (name) => {
  const month = $(`#${name}-month`), day = $(`#${name}-day`);
  month.replaceChildren(...months.map((text, i) => new Option(text, twoDigits(i + 1))));
  const showDays = (selected) => {
    const count = new Date(YEAR, Number(month.value), 0).getDate();
    day.replaceChildren(...Array.from({ length: count }, (_, i) => new Option(i + 1, twoDigits(i + 1))));
    day.value = twoDigits(Math.min(Number(selected), count));
  };
  month.addEventListener("change", () => showDays(day.value));
  return {
    get value() { return `${month.value}-${day.value}`; },
    set value(date) {
      month.value = date.slice(0, 2);
      showDays(date.slice(3));
    },
  };
};
const start = dateField("start"), end = dateField("end");

function showError(message) {
  $("#playlist-error").textContent = message;
  $("#playlist-error").hidden = !message;
}

function openDialog(playlist) {
  $("#playlist-options").open = false;
  $("#playlist-options summary").focus({ preventScroll: true });
  edited = playlist;
  revision = group().revision;
  $("#playlist-dialog-title").textContent = playlist ? `Edit ${playlist.name}` : "New playlist";
  $("#btn-save-playlist").textContent = playlist ? "Save" : "Create playlist";
  $("#playlist-name").value = playlist?.name ?? "";
  $("#playlist-copy-field").hidden = !!playlist;
  $("#playlist-copy").replaceChildren(new Option("Start with no scenes", ""), ...playlistsOf(group())
    .filter((p) => p.items.length).map((p) => new Option(`Copy the scenes from ${p.name}`, p.id)));
  start.value = playlist?.start ?? "12-01";
  end.value = playlist?.end ?? "12-31";
  $("#playlist-dated").checked = !!playlist?.start;
  $("#playlist-dates").hidden = !playlist?.start;
  $("#btn-delete-playlist").hidden = !playlist || playlist.active;
  $("#playlist-delete-note").hidden = !playlist?.active || playlistsOf(group()).length < 2;
  showError("");
  dialog.showModal();
  $("#playlist-name").focus();
}

const save = (edit) => updateGroup({ revision, playlists_edit: edit }, { onError: showError });

$("#btn-new-playlist").addEventListener("click", () => openDialog(null));
$("#btn-edit-playlist").addEventListener("click", () => openDialog(shownPlaylist()));
$("#playlist-dated").addEventListener("change", (e) => { $("#playlist-dates").hidden = !e.target.checked; });
dialog.querySelectorAll(".playlist-close").forEach((button) => button.addEventListener("click", () => dialog.close()));

$("#playlist-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("#playlist-name").value.trim();
  const dates = $("#playlist-dated").checked ? { start: start.value, end: end.value } : {};
  const result = await save(edited ? { op: "update", id: edited.id, name, ...dates }
    : { op: "add", name, copy: $("#playlist-copy").value || null, ...dates });
  if (!result) return;
  dialog.close();
  if (!edited) show(group().playlists.at(-1).id);
  feedback(edited ? "Playlist saved." : "Playlist created.");
});

$("#btn-delete-playlist").addEventListener("click", async () => {
  if (!confirm(`Delete the ${edited.name} playlist and its ${edited.items.length} scenes?`)) return;
  if (!await save({ op: "remove", id: edited.id })) return;
  dialog.close();
  feedback("Playlist deleted.");
});

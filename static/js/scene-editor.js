import { $, editorDialog, escapeHtml, feedback, flashError, fmtLength, labeledSwatches, lengthOptions, sceneKey } from "./ui.js";
import { data, editing, connected, group, setEditing } from "./state.js";
import { savePlaylist } from "./api.js";
import { moveScene } from "./playlist-actions.js";
import { buildFollowerScenes, updateFollowerDefault } from "./followers.js";
import { drawColorChips, loadImage, extractColors } from "./colors.js";
import { buildMotionEditor } from "./timeline.js";

function sceneEdits(draft) {
  return {
    colors: draft.colors, timeline: draft.timeline, lan_playback: !!draft.timeline && draft.lanPlayback,
    follower_scenes: draft.followerScenes, follower_effects: draft.followerEffects,
    follower_fixed: draft.followerFixed, length_seconds: draft.length,
  };
}

export function hasUnsavedEdits() {
  return editing && (editing.analysis || JSON.stringify(sceneEdits(editing)) !== editing.original);
}

export function canDiscardEdits() {
  return !hasUnsavedEdits() || confirm(`Discard unsaved changes to "${editing.name}"?`);
}

export function openEditor(item, index = null) {
  setEditing({
    index, item, revision: group().revision, name: item.name, colors: [...item.colors],
    timeline: item.timeline ? structuredClone(item.timeline) : null,
    lanPlayback: !!item.lan_playback, followerScenes: { ...item.follower_scenes },
    followerEffects: { ...item.follower_effects }, followerFixed: [...(item.follower_fixed || [])],
    length: item.length_seconds || null, position: 0,
  });
  editing.original = JSON.stringify(sceneEdits(editing));
  $("#editor-title").textContent = item.name;
  $(".editor-hint").textContent = index === null ? "Save to add this scene." : "Save to apply scene edits.";
  $("#editor-feedback").hidden = true;
  buildEditor();
  editorDialog.showModal();
  $(".editor-body").scrollTop = 0;
}

export function updateEditor(g) {
  const { index, item } = editing;
  const adding = index === null;
  const changed = g.revision !== editing.revision || (!adding && g.playlist[index]?.id !== item.id);
  const fields = editorDialog.querySelector(".editor-fields");
  fields.disabled = !connected || changed;
  $(".act-save").disabled = fields.disabled || !!editing.analysis;
  if (changed) {
    $("#item-info").textContent = "The playlist changed. Close this dialog and reopen the scene.";
    return;
  }
  $("#item-info").textContent = adding ? "New scene · Not yet in the playlist"
    : `${item.kind === "diy" ? "DIY" : "Govee"} scene · ${index + 1} of ${g.playlist.length}`;
  $(".act-up").disabled = index === 0;
  $(".act-down").disabled = index === g.playlist.length - 1;
  const length = fields.querySelector(".item-length select");
  const label = `Group default (${fmtLength(g.step_seconds)})`;
  if (length.options[0].text !== label) length.options[0].text = label;
  fields.querySelectorAll(".follower-choice select:not(:disabled)").forEach((select) =>
    updateFollowerDefault(select, g.follower_defaults || {}));
  fields.dispatchEvent(new Event("followerchange"));
}

// The different colors that this scene has in all playlists, each with the names of its groups.
function savedColors(item) {
  const found = new Map();
  for (const g of data.groups) {
    for (const other of g.playlist) {
      if (other.id === item.id || sceneKey(other) !== sceneKey(item)) continue;
      const key = String(other.colors);
      if (!found.has(key)) found.set(key, { colors: other.colors, groups: new Set() });
      found.get(key).groups.add(g.name);
    }
  }
  return [...found.values()];
}

function drawSavedColors(container, draft) {
  container.replaceChildren();
  for (const { colors, groups } of savedColors(draft.item)) {
    if (String(colors) === String(draft.colors)) continue;
    const names = escapeHtml([...groups].join(", "));
    const row = document.createElement("div");
    row.className = "color-offer";
    row.innerHTML = `<span>Colors in ${names}</span><span class="swatches">${labeledSwatches(colors)}</span>
      <button type="button" class="btn btn-small" aria-label="Use these colors from ${names}">Use these colors</button>`;
    row.querySelector("button").addEventListener("click", () => {
      draft.colors = [...colors];
      buildEditor();
      $(".editor-colors input").focus();
      feedback("Colors copied. Select Save to keep them.");
    });
    container.append(row);
  }
}

export function buildEditor() {
  const g = group();
  const draft = editing;
  const editor = $("#editor-template").content.firstElementChild.cloneNode(true);
  $(".editor-body").replaceChildren(editor);
  const colorsEl = editor.querySelector(".editor-colors");
  const addBtn = editor.querySelector(".act-add-color");
  const drawSaved = () => drawSavedColors(editor.querySelector(".saved-colors"), draft);
  const draw = () => {
    drawColorChips(colorsEl, draft.colors, draw, drawSaved, true);
    drawSaved();
    const preview = editor.querySelector(".photo-preview");
    preview.hidden = !draft.photo;
    if (draft.photo) {
      preview.querySelector("img").src = draft.photo.url;
      preview.querySelector(".photo-note").textContent = draft.photo.note;
    }
  };
  draw();
  const lengthSelect = editor.querySelector(".item-length select");
  lengthSelect.innerHTML = `<option value="">Group default (${fmtLength(g.step_seconds)})</option>` + lengthOptions(draft.length);
  lengthSelect.value = draft.length ? String(draft.length) : "";
  lengthSelect.addEventListener("change", () => { draft.length = Number(lengthSelect.value) || null; });
  buildFollowerScenes(editor, g, draft);
  const processMotion = buildMotionEditor(editor, draft, buildEditor);
  const photoInput = editor.querySelector(".photo-input");
  editor.querySelector(".act-photo").addEventListener("click", () => photoInput.click());
  photoInput.addEventListener("change", () => {
    colorsFromPhoto(photoInput.files[0], draft);
    photoInput.value = "";
  });
  editor.addEventListener("dragover", (e) => { e.preventDefault(); editor.classList.add("dropping"); });
  editor.addEventListener("dragleave", (e) => { if (!editor.contains(e.relatedTarget)) editor.classList.remove("dropping"); });
  editor.addEventListener("drop", (e) => {
    e.preventDefault();
    editor.classList.remove("dropping");
    const file = e.dataTransfer.files[0];
    if (!file) return;
    if (processMotion && (file.type.startsWith("video/") || /\.(gif|mov|mp4)$/i.test(file.name))) {
      processMotion(file);
    } else {
      colorsFromPhoto(file, draft);
    }
  });
  addBtn.addEventListener("click", () => {
    draft.colors.push("#FFFFFF");
    draw();
    colorsEl.lastElementChild.querySelector("input").focus();
  });
  if (draft.index === null) {
    editor.querySelector(".item-actions").hidden = true;
    updateEditor(g);
    return;
  }
  const move = async (delta) => {
    const i = draft.index;
    const j = i + delta;
    if (await moveScene(i, j) && editing === draft) {
      draft.index = j;
      draft.revision = group().revision;
      updateEditor(group());
      const button = delta < 0 ? up : down;
      const fallback = delta < 0 ? down : up;
      (button.disabled ? fallback : button).focus({ preventScroll: true });
    }
  };
  const up = editor.querySelector(".act-up");
  const down = editor.querySelector(".act-down");
  up.addEventListener("click", () => move(-1));
  down.addEventListener("click", () => move(1));
  editor.querySelector(".act-remove").addEventListener("click", async () => {
    if (!confirm(`Remove "${draft.name}" from the playlist?${hasUnsavedEdits() ? " Unsaved edits will be lost." : ""}`)) return;
    if (await savePlaylist({ op: "remove", id: draft.item.id }) && editing === draft) {
      closeEditor();
      feedback("Scene removed.");
    }
  });
  updateEditor(g);
}

$(".act-save").addEventListener("click", async () => {
  const draft = editing;
  const adding = draft.index === null;
  const changes = sceneEdits(draft);
  if (JSON.stringify(draft.timeline) === JSON.stringify(draft.item.timeline ?? null)) delete changes.timeline;
  const edit = adding ? { op: "add", item: { ...draft.item, ...changes } }
    : { op: "update", items: [{ id: draft.item.id, ...changes }] };
  if (await savePlaylist(edit) && editing === draft) {
    if (adding) draft.index = group().playlist.length - 1;
    closeEditor();
    feedback(adding ? "Scene added." : "Scene saved.");
  }
});

function cancelEditor(event) {
  event.preventDefault();
  if (!editorDialog.inert && canDiscardEdits()) closeEditor();
}

editorDialog.addEventListener("cancel", cancelEditor);
$(".editor-close").addEventListener("click", cancelEditor);
$(".act-cancel").addEventListener("click", cancelEditor);

export function discardEditor() {
  if (!editing) return;
  if (editing.photo) URL.revokeObjectURL(editing.photo.url);
  editing.analysis?.abort();
  setEditing(null);
  editorDialog.close();
  $(".editor-body").replaceChildren();
}

export function closeEditor() {
  const index = editing?.index;
  discardEditor();
  const list = $("#playlist");
  const row = index === null ? null : list.children[index] || list.lastElementChild;
  (row?.querySelector(".act-edit") || $("#btn-add-scene")).focus();
}

async function colorsFromPhoto(file, draft) {
  if (!file || !file.type.startsWith("image/")) {
    flashError("Choose an image file.");
    return;
  }
  try {
    const { img, url } = await loadImage(file);
    const colors = extractColors(img);
    if (editing !== draft) return URL.revokeObjectURL(url);
    if (draft.photo) URL.revokeObjectURL(draft.photo.url);
    if (!colors.length) {
      draft.photo = { url, note: "No bright colors found. Use a photo taken in the dark with the lights on." };
    } else {
      draft.colors = colors;
      draft.photo = { url, note: `Found ${colors.length} color${colors.length === 1 ? "" : "s"}. Change them if you want, then select Save.` };
    }
    buildEditor();
  } catch (err) {
    flashError(err.message);
  }
}

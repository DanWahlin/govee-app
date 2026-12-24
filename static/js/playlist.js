import { $, feedback, fmtLength, paletteGradient, sceneKey, sceneOptions, togglePanel } from "./ui.js";
import { data, selectedId, group, shownPlaylist } from "./state.js";
import { command, savePlaylist, busy, scenesFor } from "./api.js";
import { openEditor } from "./scene-editor.js";

let playlistKey = "";
export let rowDrag = null;

async function renderSceneOptions(g, items) {
  const select = $("#add-scene");
  const existing = new Set(items.map(sceneKey));
  const key = JSON.stringify([g.leader.id, [...existing].sort()]);
  if (select.dataset.key === key) return;
  const sameLeader = select.dataset.leader === g.leader.id;
  select.dataset.key = key;
  select.dataset.leader = g.leader.id;
  if (!sameLeader) {
    select.innerHTML = "<option>Loading scenes…</option>";
    $("#btn-add").disabled = true;
  }
  try {
    const scenes = await scenesFor(g.leader.id);
    if (select.dataset.key !== key) return;
    const selected = select.value;
    select.innerHTML = sceneOptions(scenes, "", existing) || "<option>No scenes available</option>";
    if (sameLeader && scenes[Number(selected)]) select.value = selected;
    $("#btn-add").disabled = !scenes.length;
  } catch (err) {
    if (select.dataset.key !== key) return;
    select.dataset.key = "";
    select.dataset.leader = "";
    select.innerHTML = "<option>Couldn't load scenes</option>";
  }
}

function playlistSummary(g, items) {
  const enabled = items.filter((item) => item.enabled);
  if (!enabled.length) return items.length ? `0 of ${items.length} scenes` : "No scenes";
  const total = enabled.reduce((sum, item) => sum + (item.length_seconds || g.step_seconds), 0);
  const count = enabled.length < items.length ? `${enabled.length} of ${items.length}` : enabled.length;
  return `${count} scene${items.length === 1 ? "" : "s"}, ${fmtLength(total)}`;
}

export function renderPlaylist(g) {
  const { id, active, items } = shownPlaylist(g);
  renderSceneOptions(g, items);
  $("#playlist-count").textContent = playlistSummary(g, items);
  $("#btn-capture-all").hidden = !active || !data.animation_prototype || !items.length
    || !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined";
  const key = `${g.id}:${g.revision}:${id}:${active}`;
  const list = $("#playlist");
  if (key === playlistKey) {
    markCurrentScene(g, active);
    return;
  }
  cancelRowDrag();
  playlistKey = key;

  list.innerHTML = "";
  $("#playlist-empty").hidden = items.length > 0;
  const tpl = $("#row-template");
  items.forEach((item, i) => {
    const row = tpl.content.firstElementChild.cloneNode(true);
    row.classList.toggle("disabled", !item.enabled);
    const handle = row.querySelector(".act-reorder");
    handle.disabled = items.length < 2;
    handle.setAttribute("aria-label", `Reorder ${item.name}, ${i + 1} of ${items.length}`);
    handle.addEventListener("pointerdown", (e) => startRowDrag(e, row, i));
    handle.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
      e.preventDefault();
      if (busy || rowDrag) return;
      const next = i + (e.key === "ArrowUp" ? -1 : 1);
      moveScene(i, next).then((saved) => {
        if (saved) list.children[next].querySelector(".act-reorder").focus();
      });
    });
    handle.addEventListener("click", (e) => {
      if (!e.detail) feedback("Use the up or down arrow key to move this scene.");
    });
    row.querySelector(".title-text").textContent = item.name;
    row.dataset.length = fmtLength(item.length_seconds || g.step_seconds);
    row.querySelector(".row-note").textContent = row.dataset.length;
    const enabled = row.querySelector(".act-enabled");
    enabled.setAttribute("aria-label", `Include ${item.name} in playlist`);
    enabled.checked = item.enabled;
    enabled.addEventListener("change", async () => {
      const change = { id: item.id, enabled: enabled.checked };
      if (!await savePlaylist({ op: "update", items: [change] })) enabled.checked = item.enabled;
      else if (selectedId === g.id) {
        list.children[i]?.querySelector(".act-enabled").focus();
        feedback(change.enabled ? "Scene included in rotation." : "Scene skipped in rotation.");
      }
    });
    const play = row.querySelector(".act-play");
    play.setAttribute("aria-label", `Play ${item.name}`);
    play.disabled = !active;
    play.style.backgroundImage = paletteGradient(item.colors);
    play.addEventListener("click", () => command("goto", { item_id: item.id, index: i }));
    const edit = row.querySelector(".act-edit");
    edit.setAttribute("aria-label", `Edit ${item.name}`);
    edit.addEventListener("click", () => openEditor(item, i));
    list.appendChild(row);
  });
  markCurrentScene(g, active);
}

function markCurrentScene(g, active) {
  const current = active && g.status !== "idle" && g.index != null ? $("#playlist").children[g.index] : null;
  const previous = $("#playlist .current");
  if (previous && previous !== current) {
    previous.classList.remove("current", "paused");
    previous.removeAttribute("aria-current");
    previous.querySelector(".row-note").textContent = previous.dataset.length;
  }
  if (!current) return;
  const paused = g.status === "paused";
  current.classList.add("current");
  current.classList.toggle("paused", paused);
  current.setAttribute("aria-current", "true");
  current.querySelector(".row-note").textContent = paused ? "Paused" : "Playing now";
}

async function moveScene(from, to) {
  const g = group();
  const { items } = shownPlaylist(g);
  if (from === to || to < 0 || to >= items.length) return false;
  const item = items[from];
  if (!await savePlaylist({ op: "move", id: item.id, to }) || selectedId !== g.id) return false;
  feedback(`${item.name} moved to ${to + 1} of ${items.length}.`);
  return true;
}

function startRowDrag(e, row, from) {
  if (rowDrag || busy || !e.isPrimary || e.button !== 0) return;
  const handle = e.currentTarget;
  const list = row.parentElement;
  handle.setPointerCapture(e.pointerId);
  const grab = e.clientY - row.getBoundingClientRect().top;
  // Use the remaining rows' heights so a wrapped scene name does not shift the drop target.
  const gap = parseFloat(getComputedStyle(list).rowGap);
  let offset = 0;
  const midpoints = [];
  for (const other of list.children) {
    if (other === row) continue;
    const height = other.getBoundingClientRect().height;
    midpoints.push(offset + height / 2);
    offset += height + gap;
  }
  rowDrag = { handle, row, list, from, to: from, pointerId: e.pointerId, startY: e.clientY, grab, midpoints };
}

function positionRow() {
  const drag = rowDrag;
  const { row, list, y, grab, midpoints } = drag;
  const rect = list.getBoundingClientRect();
  const top = Math.max(0, Math.min(y - rect.top - grab, rect.height - row.offsetHeight));
  const index = midpoints.findIndex((mid) => top < mid);
  drag.to = index === -1 ? midpoints.length : index;
  // Odd orders fit between the even orders of the stationary rows.
  row.style.order = 2 * drag.to + (drag.to > drag.from ? 1 : -1);
  row.style.transform = `translateY(${top - row.offsetTop}px)`;
  const edge = 64;
  const speed = y < edge && rect.top < 0 ? y - edge
    : y > innerHeight - edge && rect.bottom > innerHeight ? y - innerHeight + edge : 0;
  if (speed) {
    const before = scrollY;
    window.scrollBy(0, Math.sign(speed) * Math.ceil(Math.abs(speed) / 5));
    if (scrollY !== before) drag.frame = requestAnimationFrame(positionRow);
  }
}

function endRowDrag() {
  if (!rowDrag) return;
  const { handle, row, list, pointerId, frame } = rowDrag;
  rowDrag = null;
  cancelAnimationFrame(frame);
  if (handle.hasPointerCapture(pointerId)) handle.releasePointerCapture(pointerId);
  list.classList.remove("reordering");
  row.classList.remove("dragging");
  row.style.transform = "";
}

export function cancelRowDrag() {
  if (!rowDrag) return;
  for (const child of rowDrag.list.children) child.style.order = "";
  endRowDrag();
}

$("#playlist").addEventListener("pointermove", (e) => {
  if (e.pointerId !== rowDrag?.pointerId) return;
  const { row, list, startY } = rowDrag;
  if (!row.classList.contains("dragging")) {
    if (Math.abs(e.clientY - startY) < 5) return;
    [...list.children].forEach((child, i) => { child.style.order = 2 * i; });
    list.classList.add("reordering");
    row.classList.add("dragging");
  }
  rowDrag.y = e.clientY;
  cancelAnimationFrame(rowDrag.frame);
  positionRow();
});
$("#playlist").addEventListener("pointerup", async (e) => {
  if (e.pointerId !== rowDrag?.pointerId) return;
  const { from, to, list, row } = rowDrag;
  const rect = list.getBoundingClientRect();
  const inside = e.clientX >= rect.left && e.clientX <= rect.right && e.clientY >= rect.top && e.clientY <= rect.bottom;
  const dragged = row.classList.contains("dragging");
  if (!dragged || !inside || from === to) {
    cancelRowDrag();
    if (!dragged) feedback("Drag the handle up or down to move this scene.");
    return;
  }
  // Keep the drop position until the server returns the saved order.
  endRowDrag();
  await moveScene(from, to);
  if (row.isConnected) {
    for (const child of list.children) child.style.order = "";
  }
});
for (const event of ["pointercancel", "lostpointercapture"]) {
  $("#playlist").addEventListener(event, (e) => {
    if (e.pointerId === rowDrag?.pointerId) cancelRowDrag();
  });
}
window.addEventListener("blur", cancelRowDrag);
window.addEventListener("resize", cancelRowDrag);

$("#btn-add-scene").addEventListener("click", (e) => {
  const open = $("#add-panel").hidden;
  togglePanel(e.currentTarget, open);
  if (open) $("#add-scene").focus();
});
export function closeAddPanel() {
  togglePanel($("#btn-add-scene"), false);
  $("#btn-add-scene").focus();
}
$("#btn-cancel-add").addEventListener("click", closeAddPanel);
$("#btn-add").addEventListener("click", async () => {
  const g = group();
  const scenes = await scenesFor(g.leader.id);
  const scene = scenes[Number($("#add-scene").value)];
  if (!scene || selectedId !== g.id) return;
  if (shownPlaylist().items.some((p) => sceneKey(p) === sceneKey(scene)) &&
      !confirm(`${scene.name} is already in the playlist. Add it again?`)) {
    $("#add-scene").focus();
    return;
  }
  closeAddPanel();
  openEditor({ kind: scene.kind, name: scene.name, value: scene.value, enabled: true, colors: ["#FF0000", "#FFF0E0"] });
});

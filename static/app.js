const $ = (sel) => document.querySelector(sel);
const DURATIONS = [30, 60, 120, 300, 600, 900, 1200, 1800, 2700, 3600];
const ICICLE_MODELS = new Set(["H80D1", "H70D1", "H70D2"]);
const ICICLE_LEDS_PER_STRAND = [3, 5, 7, 5, 3];
const ICICLE_PREVIEW_STRANDS = 10;
const MIX_SECONDS = { mix: 2, "blocks-mix": 4.5 };
const palettePreviews = new WeakMap();
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const editorDialog = $("#editor-dialog");

let data = null;          // full /api/state response
let receivedAt = 0;
let selectedId = decodeURIComponent(location.hash.slice(1)) || null;
let editing = null;
let playlistKey = "";
let rowDrag = null;
let busy = false;
let connected = false;
let requestVersion = 0;
let pendingScene = null;
let dialogGroupId = null; // null = creating
const sceneCache = new Map(); // leader id -> Promise<scenes[]>

/* ---------- API ---------- */
async function api(path, body, signal) {
  const res = await fetch(path, body === undefined ? { signal } : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const json = await res.json();
  if (!res.ok) throw new Error(json.error || `Request failed (${res.status})`);
  return json;
}

let feedbackTimer;
function feedback(message, error = false) {
  const el = editorDialog.open ? $("#editor-feedback") : $("#feedback");
  clearTimeout(feedbackTimer);
  $("#feedback").hidden = true;
  el.textContent = message;
  el.classList.toggle("error", error);
  el.hidden = false;
  feedbackTimer = setTimeout(() => { el.hidden = true; }, error ? 6000 : 2500);
}

function flashError(message) {
  feedback(message, true);
}

async function act(path, body, { onError = flashError } = {}) {
  if (!connected || busy) {
    onError(connected ? "Wait for the current request to finish." : "Disconnected. Try again when the app reconnects.");
    return null;
  }
  busy = true;
  requestVersion++;
  const savingPlaylist = !!body.playlist;
  const focus = document.activeElement;
  if (savingPlaylist) $(".playlist").inert = editorDialog.inert = true;
  try {
    const result = await api(path, body);
    apply(result);
    return result;
  } catch (err) {
    if (err instanceof TypeError) setConnected(false);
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

const group = () => data && data.groups.find((g) => g.id === selectedId);
const groupPath = (suffix = "") => `/api/groups/${encodeURIComponent(selectedId)}${suffix}`;
const command = (action, extra = {}) => act(groupPath("/command"), { action, ...extra });
const updateGroup = (body) => act(groupPath(), body);
const savePlaylist = (playlist) => updateGroup({ playlist });

async function saveSetting(changes) {
  const id = selectedId;
  const result = await updateGroup(changes);
  if (id !== selectedId) return;
  if (result) {
    feedback("Group settings saved.");
  } else {
    $("#duration").value = String(group().step_seconds);
    $("#follow").checked = group().follow_schedule;
    renderFollowerDefaults(group(), true);
  }
}

function scenesFor(leaderId) {
  if (!sceneCache.has(leaderId)) {
    const p = api(`/api/scenes?device=${encodeURIComponent(leaderId)}`).then((r) => r.scenes);
    p.catch(() => sceneCache.delete(leaderId));
    sceneCache.set(leaderId, p);
  }
  return sceneCache.get(leaderId);
}

/* ---------- helpers ---------- */
function fmt(seconds) {
  if (seconds == null) return "—";
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
const fmtLength = (s) => (s % 3600 === 0 ? `${s / 3600}h` : s % 60 === 0 ? `${s / 60}m` : s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`);
const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const swatches = (colors) => colors.map((c) => `<span class="swatch" style="background:${c};color:${c}"></span>`).join("");
const sceneKey = (s) => `${s.kind}:${JSON.stringify(s.value)}`;

function showNotice(text, isError) {
  const el = $("#notice");
  el.hidden = !text;
  if (el.textContent !== text) el.textContent = text;
  el.classList.toggle("error", !!isError);
}

function nextEnabled(g, index) {
  const enabled = g.playlist.map((p, i) => (p.enabled ? i : null)).filter((i) => i != null);
  if (!enabled.length) return null;
  const pos = enabled.indexOf(index);
  return pos === -1 ? enabled[0] : enabled[(pos + 1) % enabled.length];
}

/* ---------- render ---------- */
function apply(next) {
  data = next;
  receivedAt = performance.now();
  if (data.created) selectGroup(data.created);
  if (!group() && data.groups.length) selectGroup(data.groups[0].id, true);
  if (!data.groups.length) {
    cancelRowDrag();
    discardEditor();
  }
  render();
}

function selectGroup(id, replace = false) {
  if (selectedId !== id) {
    discardEditor();
    selectedId = id;
    playlistKey = "";
    togglePanel($("#btn-add-scene"), false);
    $(".activity").open = false;
    showNotice("");
  }
  const hash = `#${encodeURIComponent(id)}`;
  if (location.hash !== hash) history[replace ? "replaceState" : "pushState"](null, "", hash);
}

function render() {
  if (!data) return;
  const usage = $("#usage");
  $("#simulation").hidden = !data.simulated;
  usage.hidden = !!data.simulated;
  usage.textContent = `${data.usage.today.toLocaleString()} of ${data.usage.limit.toLocaleString()} API calls`;
  usage.classList.toggle("warn", data.usage.today > data.usage.limit * 0.8);

  renderTabs();
  const g = group();
  $(".tabs-bar").hidden = !g;
  $("#empty").hidden = !!g;
  $("#group-view").hidden = !g;
  if (!g) return;

  const active = g.status !== "idle";
  const current = g.current;
  const pill = $("#status-pill");
  pill.className = "pill " + (g.error ? "pill-error" : g.status === "playing" ? "pill-playing" : g.status === "paused" ? "pill-paused" : "");
  pill.textContent = g.error ? "Error" : { playing: "Playing", paused: "Paused", idle: "Idle" }[g.status];

  renderScenePicker(g);
  $("#scene-swatches").innerHTML = active && current ? swatches(current.colors) : "";
  const nextIdx = nextEnabled(g, g.index);
  $("#next-up").textContent = active && nextIdx != null && nextIdx !== g.index ? `Next: ${g.playlist[nextIdx].name}` : "";

  $("#btn-main span").textContent = g.status === "playing" ? "Pause" : g.status === "paused" ? "Resume" : "Start show";
  $("#btn-main path").setAttribute("d", g.status === "playing" ? "M4 3h4v14H4zm8 0h4v14h-4z" : "M5 3v14l11-7z");
  $("#btn-prev").disabled = $("#btn-next").disabled = nextIdx == null;
  $("#btn-main").disabled = nextIdx == null && !active;
  $("#btn-stop").disabled = !active && g.leader.power !== 1;

  if (g.waiting) showNotice(`Waiting ${Math.ceil(g.waiting)}s for Govee's rate limit…`);
  else if (g.error) showNotice(g.error, true);
  else showNotice("");

  const duration = $("#duration");
  if (document.activeElement !== duration) {
    duration.innerHTML = lengthOptions(g.step_seconds);
    duration.value = String(g.step_seconds);
  }
  $("#follow").checked = g.follow_schedule;

  renderLights(g);
  renderPlaylist(g);
  if (editing) updateEditor(g);
  renderEvents(g);
  renderFollowerDefaults(g);
  tick();
}

function renderScenePicker(g) {
  const picker = $("#scene-name");
  const key = JSON.stringify(g.playlist.map((p) => [p.name, p.enabled]));
  if (picker.dataset.key !== key) {
    picker.dataset.key = key;
    picker.replaceChildren(new Option("Nothing playing", ""));
    g.playlist.forEach((item, index) =>
      picker.add(new Option(item.enabled ? item.name : `${item.name} (not in rotation)`, index)));
  }
  picker.options[0].disabled = true;
  const pending = pendingScene?.groupId === g.id;
  picker.disabled = !g.playlist.length || pending;
  picker.value = pending ? pendingScene.index : g.current && g.status !== "idle" ? String(g.index) : "";
}

function renderTabs() {
  const tabs = $("#tabs");
  const key = JSON.stringify(data.groups.map((g) => [g.id, g.name, g.status]) .concat([selectedId]));
  if (tabs.dataset.key === key) return;
  tabs.dataset.key = key;
  tabs.innerHTML = "";
  data.groups.forEach((g) => {
    const b = document.createElement("button");
    b.className = "tab";
    b.setAttribute("aria-pressed", String(g.id === selectedId));
    b.innerHTML = `<i class="dot ${g.status === "playing" ? "on" : g.status === "paused" ? "paused" : ""}"></i>${escapeHtml(g.name)}`;
    b.addEventListener("click", () => {
      if (g.id === selectedId || !canDiscardEdits()) return;
      selectGroup(g.id);
      render();
      $('#tabs [aria-pressed="true"]').focus();
    });
    tabs.appendChild(b);
  });
}

function renderLights(g) {
  const active = g.status !== "idle";
  const colors = active && g.current ? g.current.colors : null;
  $("#preview-note").textContent = data.simulated ? "No commands go to real lights." :
    "This shows app commands, not live readings. For a follower's own scene, only the name is available. Set effects in Group settings or edit a scene.";
  $("#leader-name").textContent = g.leader.name;
  const on = g.leader.power === 1 || active;
  $("#leader-state").innerHTML = `<i class="dot ${on ? "on" : ""}"></i>${g.leader.online === false ? "Offline" : on ? "On" : "Off"}`;
  $(".lead").classList.toggle("compact", g.followers.length > 0 && g.leader.online !== false);
  $("#leader-scene").textContent = colors ? `${g.current.kind === "diy" ? "DIY scene" : "Scene"} · ${g.current.name}` : "No scene";

  const wrap = $("#followers");
  const followers = g.followers.map((f) => ({
    ...f, icicles: /icicle/i.test(f.name) || ICICLE_MODELS.has(data.devices.find((d) => d.id === f.id)?.sku),
  }));
  const key = JSON.stringify(followers);
  if (wrap.dataset.key !== key) {
    wrap.dataset.key = key;
    $("#strand-note").hidden = !followers.some((f) => f.icicles);
    wrap.innerHTML = followers.map((f) => {
      const body = f.icicles ? renderIcicles(f.segments || ICICLE_PREVIEW_STRANDS)
        : f.segments
          ? `<div class="strip">${renderSweepParts("seg", f.segments)}</div>`
          : `<div class="solid"></div>`;
      return `<div class="device follower">
        <div class="device-head">
          <span class="device-name">${escapeHtml(f.name)}</span>
          <span class="dot-label"><i class="dot"></i><span class="lbl"></span></span>
        </div>
        <div class="visual" aria-hidden="true">${body}</div>
      </div>`;
    }).join("") || `<p class="muted small empty-list">Use <b>Group options → Edit group</b> to add follower lights.</p>`;
  }
  [...wrap.querySelectorAll(".follower")].forEach((el, i) => {
    const f = followers[i];
    const ownScene = active && g.current?.follower_scenes?.[f.id];
    const liveEffect = active && !ownScene && (g.effects?.targets[f.id]
      || (data.simulated && g.current?.follower_effects?.[f.id]));
    const failed = g.effects?.failed.includes(f.id);
    const lan = g.animation?.targets.includes(f.id);
    const sent = g.animation?.sent[f.id];
    const followerColors = ownScene ? null : liveEffect ? colors :
      lan ? (sent ? [sent] : null) : colors && (f.segments ? colors : [colors[0]]);
    el.querySelector(".dot").classList.toggle("on", !!ownScene || !!followerColors?.some((color) => color !== "#000000"));
    el.querySelector(".lbl").textContent = ownScene ? `Govee scene · ${ownScene.name}`
      : liveEffect ? (failed ? "LAN effect failed" : data.follower_effects[liveEffect])
      : lan ? (g.animation.failed.includes(f.id) ? "LAN update failed" : "LAN · Whole light")
      : colors ? (f.segments ? `Fixed · ${f.segments} segments` : "Fixed · Whole light") : "No color set";
    const visual = el.querySelector(".visual");
    if (liveEffect && !failed) visual.dataset.previewEffect = liveEffect;
    else delete visual.dataset.previewEffect;
    visual.classList.toggle("own-scene", !!ownScene);
    visual.title = ownScene ? "This light plays its own Govee animation. The app can't show its frames."
      : followerColors ? `Preview colors: ${followerColors.join(", ")}` : "";
    const interval = MIX_SECONDS[liveEffect];
    if (interval && followerColors && !failed) {
      const key = JSON.stringify([g.id, g.index, liveEffect, followerColors]);
      if (palettePreviews.get(visual)?.key !== key) {
        palettePreviews.set(visual, { key, colors: followerColors, interval, started: performance.now(), step: -1 });
      }
      updatePalettePreview(visual);
    } else {
      palettePreviews.delete(visual);
      paintFollowerColors(visual, followerColors);
    }
  });
}

function paintFollowerColors(visual, colors, offset = 0) {
  visual.querySelectorAll(".icicle, .seg, .solid").forEach((part, k) => {
    const c = colors ? colors[(k + offset) % colors.length] : "";
    part.style.setProperty("--light-color", c);
    part.classList.toggle("lit", !!c && c !== "#000000");
  });
}

function updatePalettePreview(visual) {
  const preview = palettePreviews.get(visual);
  if (!preview) return;
  const step = reducedMotion.matches ? 0 : Math.floor((performance.now() - preview.started) / (preview.interval * 1000));
  if (step === preview.step) return;
  preview.step = step;
  paintFollowerColors(visual, preview.colors, step);
}

function renderIcicles(strands) {
  const drops = Array.from({ length: strands }, (_, i) =>
    `<span class="icicle" style="--strand-position:${strands > 1 ? i / (strands - 1) : 0}">${renderSweepParts("icicle-led", ICICLE_LEDS_PER_STRAND[i % ICICLE_LEDS_PER_STRAND.length])}</span>`);
  return `<div class="icicles" style="--strands:${strands}">${drops.join("")}</div>`;
}

function renderSweepParts(className, count) {
  return Array.from({ length: count }, (_, i) => {
    const position = i / Math.max(1, count - 1);
    return `<span class="${className}" style="--sweep-position:${position}"></span>`;
  }).join("");
}

async function renderSceneOptions(g) {
  const select = $("#add-scene");
  const existing = new Set(g.playlist.map(sceneKey));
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
    const opt = (s, i) => `<option value="${i}">${escapeHtml(s.name)}${existing.has(sceneKey(s)) ? " (Already in playlist)" : ""}</option>`;
    const diy = scenes.map((s, i) => [s, i]).filter(([s]) => s.kind === "diy");
    const builtIn = scenes.map((s, i) => [s, i]).filter(([s]) => s.kind !== "diy");
    select.innerHTML = !scenes.length ? "<option>No scenes available</option>" :
      (diy.length ? `<optgroup label="My DIY scenes">${diy.map(([s, i]) => opt(s, i)).join("")}</optgroup>` : "") +
      (builtIn.length ? `<optgroup label="Govee scenes">${builtIn.map(([s, i]) => opt(s, i)).join("")}</optgroup>` : "");
    if (sameLeader && scenes[Number(selected)]) select.value = selected;
    $("#btn-add").disabled = !scenes.length;
  } catch (err) {
    if (select.dataset.key !== key) return;
    select.dataset.key = "";
    select.dataset.leader = "";
    select.innerHTML = "<option>Couldn't load scenes</option>";
  }
}

function renderPlaylist(g) {
  renderSceneOptions(g);
  $("#playlist-count").textContent = `· ${g.playlist.length}`;
  $("#btn-capture-all").hidden = !data.animation_prototype || !g.playlist.length
    || !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined";
  const key = JSON.stringify([g.id, g.playlist]);
  const list = $("#playlist");
  if (key === playlistKey) {
    markCurrentScene(g);
    return;
  }
  cancelRowDrag();
  playlistKey = key;

  list.innerHTML = "";
  $("#playlist-empty").hidden = g.playlist.length > 0;
  const tpl = $("#row-template");
  g.playlist.forEach((item, i) => {
    const row = tpl.content.firstElementChild.cloneNode(true);
    row.classList.toggle("disabled", !item.enabled);
    row.querySelector(".row-num").textContent = i + 1;
    const handle = row.querySelector(".act-reorder");
    handle.disabled = g.playlist.length < 2;
    handle.setAttribute("aria-label", `Reorder ${item.name}, ${i + 1} of ${g.playlist.length}`);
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
    if (item.length_seconds) {
      const length = row.querySelector(".tag-length");
      length.hidden = false;
      length.textContent = fmtLength(item.length_seconds);
      length.title = "This item's scene length";
    }
    row.querySelector(".swatches").innerHTML = swatches(item.colors);
    const enabled = row.querySelector(".act-enabled");
    enabled.setAttribute("aria-label", `Include ${item.name} in playlist`);
    enabled.checked = item.enabled;
    enabled.addEventListener("change", async () => {
      const playlist = clonePlaylist(g);
      playlist[i].enabled = enabled.checked;
      if (!await savePlaylist(playlist)) enabled.checked = item.enabled;
      else if (selectedId === g.id) {
        list.children[i]?.querySelector(".act-enabled").focus();
        feedback(playlist[i].enabled ? "Scene included in rotation." : "Scene skipped in rotation.");
      }
    });
    const play = row.querySelector(".act-play");
    play.setAttribute("aria-label", `Play ${item.name}`);
    play.addEventListener("click", () => command("goto", { index: i }));
    const edit = row.querySelector(".act-edit");
    edit.setAttribute("aria-label", `Edit ${item.name}`);
    edit.addEventListener("click", () => openEditor(item, i));
    list.appendChild(row);
  });
  markCurrentScene(g);
}

function markCurrentScene(g) {
  const current = g.status !== "idle" && g.index != null ? $("#playlist").children[g.index] : null;
  const previous = $("#playlist .current");
  if (current === previous) return;
  previous?.classList.remove("current");
  previous?.removeAttribute("aria-current");
  current?.classList.add("current");
  current?.setAttribute("aria-current", "true");
}

async function moveScene(from, to) {
  const g = group();
  if (from === to || to < 0 || to >= g.playlist.length) return false;
  const playlist = clonePlaylist(g);
  const [item] = playlist.splice(from, 1);
  playlist.splice(to, 0, item);
  if (!await savePlaylist(playlist) || selectedId !== g.id) return false;
  feedback(`${item.name} moved to ${to + 1} of ${playlist.length}.`);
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

function cancelRowDrag() {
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

function sceneEdits(draft) {
  return {
    colors: draft.colors, timeline: draft.timeline, lan_playback: !!draft.timeline && draft.lanPlayback,
    follower_scenes: draft.followerScenes, follower_effects: draft.followerEffects,
    follower_fixed: draft.followerFixed, length_seconds: draft.length,
  };
}

function hasUnsavedEdits() {
  return editing && (editing.analysis || JSON.stringify(sceneEdits(editing)) !== editing.original);
}

function canDiscardEdits() {
  return !hasUnsavedEdits() || confirm(`Discard unsaved changes to "${editing.name}"?`);
}

function openEditor(item, index = null) {
  editing = {
    index, item, leaderId: group().leader.id, name: item.name, colors: [...item.colors], timeline: item.timeline ? structuredClone(item.timeline) : null,
    lanPlayback: !!item.lan_playback, followerScenes: { ...item.follower_scenes },
    followerEffects: { ...item.follower_effects }, followerFixed: [...(item.follower_fixed || [])],
    length: item.length_seconds || null, position: 0,
  };
  editing.original = JSON.stringify(sceneEdits(editing));
  $("#editor-title").textContent = item.name;
  $(".editor-hint").textContent = index === null ? "Save to add this scene." : "Save to apply scene edits.";
  $("#editor-feedback").hidden = true;
  buildEditor();
  editorDialog.showModal();
  $(".editor-body").scrollTop = 0;
}

function updateEditor(g) {
  const { index, item } = editing;
  const adding = index === null;
  const changed = g.leader.id !== editing.leaderId ||
    (!adding && (!g.playlist[index] || sceneKey(g.playlist[index]) !== sceneKey(item)));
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

function buildEditor() {
  const g = group();
  const draft = editing;
  const editor = $("#editor-template").content.firstElementChild.cloneNode(true);
  $(".editor-body").replaceChildren(editor);
  const colorsEl = editor.querySelector(".editor-colors");
  const addBtn = editor.querySelector(".act-add-color");
  const draw = () => {
    colorsEl.innerHTML = "";
    draft.colors.forEach((c, k) => {
      const chip = document.createElement("div");
      chip.className = "color-chip";
      chip.innerHTML = `<input type="color" value="${c}" aria-label="Color ${k + 1}"><code>${c}</code>
        <button type="button" title="Remove color" aria-label="Remove color ${k + 1}">×</button>`;
      const input = chip.querySelector("input");
      input.addEventListener("input", () => {
        draft.colors[k] = input.value.toUpperCase();
        chip.querySelector("code").textContent = draft.colors[k];
      });
      const remove = chip.querySelector("button");
      remove.disabled = draft.colors.length === 1;
      remove.addEventListener("click", () => {
        draft.colors.splice(k, 1);
        draw();
        colorsEl.children[Math.min(k, draft.colors.length - 1)].querySelector("input").focus();
      });
      colorsEl.appendChild(chip);
    });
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
  const processMotion = buildMotionEditor(editor, draft);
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
    const playlist = clonePlaylist(group());
    playlist.splice(draft.index, 1);
    if (await savePlaylist(playlist) && editing === draft) {
      closeEditor();
      feedback("Scene removed.");
    }
  });
  updateEditor(g);
}

$(".act-save").addEventListener("click", async () => {
  const draft = editing;
  const playlist = clonePlaylist(group());
  const adding = draft.index === null;
  if (adding) {
    playlist.push({ ...draft.item, ...sceneEdits(draft) });
  } else {
    Object.assign(playlist[draft.index], sceneEdits(draft));
  }
  if (await savePlaylist(playlist) && editing === draft) {
    if (adding) draft.index = playlist.length - 1;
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

function discardEditor() {
  if (!editing) return;
  if (editing.photo) URL.revokeObjectURL(editing.photo.url);
  editing.analysis?.abort();
  editing = null;
  editorDialog.close();
  $(".editor-body").replaceChildren();
}

function closeEditor() {
  const index = editing?.index;
  discardEditor();
  const list = $("#playlist");
  const row = index === null ? null : list.children[index] || list.lastElementChild;
  (row?.querySelector(".act-edit") || $("#btn-add-scene")).focus();
}

// Options for a scene length select. Keeps a saved length that isn't in the list.
const lengthOptions = (selected) => [...new Set([...DURATIONS, selected].filter(Boolean))]
  .sort((a, b) => a - b).map((s) => `<option value="${s}">${fmtLength(s)}</option>`).join("");

const clonePlaylist = (g) => g.playlist.map((p) => ({ ...p, colors: [...p.colors] }));

/* ---------- follower scenes ---------- */
const FOLLOWER_EFFECT_HELP = {
  "sweep-down": "Moves a band of color from top to bottom. Each pass takes 2 seconds.",
  "sweep-up": "Moves a band of color from bottom to top. Each pass takes 2 seconds.",
  fade: "Brightens and dims the item's colors together. Each cycle takes 2 seconds.",
  mix: `Shifts colors by one segment every ${MIX_SECONDS.mix} seconds.`,
  "blocks-right": "Moves right by 8 strands every 2 seconds.",
  "blocks-left": "Moves left by 8 strands every 2 seconds.",
  "blocks-mix": `Shifts colors in blocks of 8 strands every ${MIX_SECONDS["blocks-mix"]} seconds.`,
};
const FIXED_FOLLOWER_HELP = "Uses the playlist item's colors instead of a follower scene or effect.";

function followerEffectHelp(effect) {
  return `${FOLLOWER_EFFECT_HELP[effect] || "Animates the light with the item's colors."} Requires LAN Control.`;
}

function followerSceneHelp(kind) {
  return kind === "diy" ? "Plays this light's DIY scene." : "Plays this light's Govee scene.";
}

function setFollowerHelp(select, text) {
  const help = select.parentElement.nextElementSibling;
  if (help.textContent !== text) help.textContent = text;
}

function updateFollowerDefault(select, defaults) {
  const id = select.dataset.followerId;
  const scene = defaults.follower_scenes?.[id];
  const effect = defaults.follower_effects?.[id];
  const name = scene?.name || data.follower_effects?.[effect] || "Fixed colors";
  const option = select.options[0];
  const text = `Group default (${name})`;
  if (option.text !== text) option.text = text;
  if (select.value === "") {
    const description = scene ? followerSceneHelp(scene.kind)
      : effect ? followerEffectHelp(effect) : FIXED_FOLLOWER_HELP;
    setFollowerHelp(select, description);
  }
}

// A follower choice is "fixed", "effect:<key>", or "scene:<index in scenesFor(follower)>".
// `choices` holds follower_scenes, follower_effects, and, for an item, follower_fixed.
function followerSelect(f, choices, onChange) {
  const isItem = !!choices.follower_fixed;
  const row = document.createElement("div");
  row.className = "follower-choice";
  const label = document.createElement("label");
  label.className = "follower-scene";
  const select = document.createElement("select");
  select.className = "select";
  select.dataset.followerId = f.id;
  select.disabled = true;
  select.innerHTML = "<option>Loading scenes…</option>";
  const help = document.createElement("div");
  help.className = "follower-help muted small";
  help.id = `follower-help-${isItem ? "item" : "settings"}-${encodeURIComponent(f.id)}`;
  select.setAttribute("aria-describedby", help.id);
  label.append(Object.assign(document.createElement("span"), { textContent: f.name }), select);
  row.append(label, help);
  scenesFor(f.id).then((scenes) => {
    const opt = (s, k) => `<option value="scene:${k}">${escapeHtml(s.name)}</option>`;
    const indexed = scenes.map((s, k) => [s, k]);
    const diy = indexed.filter(([s]) => s.kind === "diy");
    const builtIn = indexed.filter(([s]) => s.kind !== "diy");
    const own = Object.entries(data.follower_effects || {}).filter(([key]) => f.effects?.includes(key));
    select.innerHTML = (isItem ? '<option value="">Group default</option><option value="fixed">Fixed colors</option>'
      : '<option value="">Fixed colors</option>') +
      (own.length ? `<optgroup label="LAN effects">${own.map(([key, name]) => `<option value="effect:${key}">${escapeHtml(name)}</option>`).join("")}</optgroup>` : "") +
      (diy.length ? `<optgroup label="My DIY scenes">${diy.map(([s, k]) => opt(s, k)).join("")}</optgroup>` : "") +
      (builtIn.length ? `<optgroup label="Govee scenes">${builtIn.map(([s, k]) => opt(s, k)).join("")}</optgroup>` : "");
    const scene = choices.follower_scenes?.[f.id];
    const effect = choices.follower_effects?.[f.id];
    const k = scene ? scenes.findIndex((s) => sceneKey(s) === sceneKey(scene)) : -1;
    select.value = choices.follower_fixed?.includes(f.id) ? "fixed"
      : effect && own.some(([key]) => key === effect) ? `effect:${effect}` : k >= 0 ? `scene:${k}` : "";
    if (select.selectedIndex < 0) select.selectedIndex = 0;
    const updateHelp = () => {
      if (isItem) updateFollowerDefault(select, group()?.follower_defaults || {});
      const value = select.value;
      if (value.startsWith("scene:")) setFollowerHelp(select, followerSceneHelp(scenes[Number(value.slice(6))].kind));
      else if (value.startsWith("effect:")) setFollowerHelp(select, followerEffectHelp(value.slice(7)));
      else if (!isItem || value === "fixed") setFollowerHelp(select, FIXED_FOLLOWER_HELP);
    };
    updateHelp();
    select.disabled = false;
    select.addEventListener("change", () => {
      updateHelp();
      onChange(select.value, scenes);
    });
  }).catch(() => {
    select.innerHTML = "<option>Couldn't load scenes</option>";
  });
  return row;
}

function setFollowerChoice(choices, id, value, scenes) {
  delete choices.follower_scenes[id];
  delete choices.follower_effects[id];
  if (choices.follower_fixed) choices.follower_fixed = choices.follower_fixed.filter((f) => f !== id);
  if (value === "fixed" && choices.follower_fixed) choices.follower_fixed.push(id);
  else if (value.startsWith("effect:")) choices.follower_effects[id] = value.slice(7);
  else if (value.startsWith("scene:")) choices.follower_scenes[id] = scenes[Number(value.slice(6))];
}

function renderFollowerDefaults(g, reset = false) {
  const panel = $("#follower-defaults");
  $("#follower-defaults-field").hidden = !g.followers.length;
  const key = JSON.stringify([g.id, g.followers, g.follower_defaults]);
  if (!reset && panel.dataset.key === key) return;
  const focused = panel.contains(document.activeElement) ? document.activeElement.dataset.followerId : null;
  panel.dataset.key = key;
  panel.innerHTML = "";
  const d = g.follower_defaults || {};
  g.followers.forEach((f) => {
    const row = followerSelect(f, d, (value, scenes) => {
      const choices = { follower_scenes: { ...d.follower_scenes }, follower_effects: { ...d.follower_effects } };
      setFollowerChoice(choices, f.id, value, scenes);
      saveSetting(choices);
    });
    panel.append(row);
    if (f.id === focused) queueMicrotask(() => row.querySelector("select").focus({ preventScroll: true }));
  });
}

function buildFollowerScenes(editor, g, draft) {
  const panel = editor.querySelector(".follower-scenes");
  panel.innerHTML = "";
  if (!g.followers.length) return;
  const heading = document.createElement("h3");
  heading.textContent = "Follower lights";
  panel.append(heading);
  const choices = { follower_scenes: draft.followerScenes, follower_effects: draft.followerEffects,
                    follower_fixed: draft.followerFixed };
  g.followers.forEach((f) => {
    panel.append(followerSelect(f, choices, (value, scenes) => {
      setFollowerChoice(choices, f.id, value, scenes);
      draft.followerFixed = choices.follower_fixed;
      editor.dispatchEvent(new Event("followerchange"));
    }));
  });
}

// Followers that play an item's video timeline, by the same rules as follower_choices() in app.py:
// a Govee scene or a supported LAN effect, from the item or else the group, wins over the timeline.
function timelineFollowers(g, draft) {
  const item = { follower_scenes: draft.followerScenes, follower_effects: draft.followerEffects };
  const defaults = g.follower_defaults || {};
  return g.followers.filter((f) => {
    if (draft.followerFixed?.includes(f.id)) return true;
    const choice = (source) => source.follower_scenes?.[f.id] ? "scene"
      : source.follower_effects?.[f.id] ? (f.effects?.includes(source.follower_effects[f.id]) ? "effect" : "none") : null;
    const effective = choice(item) ?? choice(defaults);
    return !effective || effective === "none";
  });
}

/* ---------- animation timeline ---------- */
async function analyzeClip(file, signal, saveAs) {
  const query = saveAs ? `?save=${encodeURIComponent(saveAs)}&ext=${file.name.split(".").pop()}` : "";
  const response = await fetch(`/api/animation/analyze${query}`, {
    method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file, signal,
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `Analysis failed (${response.status}).`);
  return result;
}

async function analyzeMotion(draft, file) {
  if (!file || draft.analysis) return;
  if (file.size > 64 * 1024 * 1024) {
    draft.motionStatus = "Choose a file up to 64 MiB.";
    draft.motionError = true;
    buildEditor();
    return;
  }
  const controller = new AbortController();
  draft.analysis = controller;
  draft.previewStart = null;
  draft.motionStatus = "Analyzing the clip…";
  draft.motionError = false;
  buildEditor();
  try {
    const result = await analyzeClip(file, controller.signal);
    draft.timeline = result;
    draft.position = 0;
    draft.motionStatus = `${result.cues.length} color cues ready. Preview or edit them, then select Save.`;
  } catch (err) {
    if (err.name !== "AbortError") {
      draft.motionStatus = err.message;
      draft.motionError = true;
    }
  } finally {
    draft.analysis = null;
    if (editing === draft) buildEditor();
  }
}

/* ---------- camera capture ---------- */
// Plays an item so the lead light runs its scene, records the camera, then analyzes the clip.
// One item fills the open editor; "Colors from video" records or reloads each chosen item and shows a review.
const CAPTURE_SECONDS = 20;
const CAPTURE_START_DELAY_MS = 1500;
const CAPTURE_TYPES = ["video/mp4", "video/webm;codecs=vp9", "video/webm"];
const AUTO_COLORS = 6; // the automatic analysis suggests up to this many; you can add more in the review
const camera = { stream: null, recorder: null, timer: null, draft: null, bulk: null, review: null, cancelled: false };

function cameraStatus(text, error = false) {
  const status = $("#camera-status");
  status.textContent = text;
  status.classList.toggle("error", error);
}

function showCameraDialog(title, startText, useCamera = true) {
  camera.cancelled = false;
  camera.review = null;
  $("#camera-dialog").classList.remove("reviewing");
  $("#camera-title").textContent = title;
  $("#camera-start").textContent = startText;
  $("#camera-start").hidden = false;
  $("#camera-stop").hidden = $("#camera-review").hidden = true;
  $("#camera-start").disabled = $("#camera-device").disabled = true;
  $("#camera-dialog").showModal();
  showCameraControls(useCamera);
}

function showCameraControls(on) {
  $("#camera-field").hidden = $("#camera-video").hidden = !on;
  if (!on) return stopCamera();
  if (camera.stream) return;
  const select = $("#camera-device");
  if (select.options.length > 1) {
    if (select.value) startCamera(select.value);
    else cameraStatus("Choose the camera that points at the lead light.");
    return;
  }
  cameraStatus("Finding cameras…");
  startCamera(null);
}

function openCamera(draft) {
  camera.draft = draft;
  camera.bulk = null;
  $("#camera-items").hidden = $("#camera-mode").hidden = true;
  $("#camera-device").innerHTML = "";
  showCameraDialog("Capture from camera", `Play scene and record ${CAPTURE_SECONDS} s`);
}

// Same file name rule as the server's capture_path.
const captureName = (name) => name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);

async function openBulkCapture() {
  const g = group();
  if (!g?.playlist.length || !canDiscardEdits()) return;
  if (editing) closeEditor();
  camera.draft = null;
  let saved = new Set();
  try {
    saved = new Set((await (await fetch("/api/captures")).json()).saved);
  } catch { /* no saved videos to offer */ }
  camera.bulk = { groupId: g.id, results: [], stopped: false, saved };
  $("#camera-items .camera-rows").innerHTML = g.playlist.map((item, i) => `<label class="camera-row">
      <input type="checkbox" value="${i}" ${item.enabled ? "checked" : ""}>
      <span class="name">${i + 1}. ${escapeHtml(item.name)}</span>
      ${saved.has(captureName(item.name)) ? '<span class="tag tag-saved">Saved video</span>' : ""}
      <span class="item-colors">${swatches(item.colors)}</span></label>`).join("");
  $("#camera-items").hidden = $("#camera-mode").hidden = false;
  $("#camera-items").disabled = false;
  $("#camera-device").innerHTML = "";
  const mode = saved.size ? "saved" : "record";
  showCameraDialog("Colors from video", "", mode === "record");
  setBulkMode(mode);
}

function setBulkMode(mode) {
  if (!camera.bulk) return;
  camera.bulk.mode = mode;
  $("#camera-mode").querySelectorAll("button").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === mode);
    b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
  });
  $("#camera-items-label").textContent = mode === "saved" ? "Items to review" : "Items to record";
  if (mode === "saved") cameraStatus("Change the colors from the saved videos. The lights and the camera are not used.");
  showCameraControls(mode === "record");
  updateBulkStart();
}

function bulkPicks() {
  return [...$("#camera-items").querySelectorAll("input:checked")].map((box) => Number(box.value));
}

function updateBulkStart() {
  if (!camera.bulk || camera.review) return;
  const count = bulkPicks().length;
  const items = `${count} item${count === 1 ? "" : "s"}`;
  if (camera.bulk.mode === "saved") {
    $("#camera-start").textContent = count ? `Review ${items}` : "Choose items";
    $("#camera-start").disabled = !count;
    return;
  }
  const minutes = Math.ceil((count * (CAPTURE_SECONDS + CAPTURE_START_DELAY_MS / 1000)) / 60);
  $("#camera-start").textContent = count ? `Record ${items} (${minutes} min)` : "Choose items";
  $("#camera-start").disabled = !count || !camera.stream;
}

async function startCamera(deviceId) {
  stopCamera();
  const size = { width: { ideal: 1280 }, height: { ideal: 720 } };
  try {
    camera.stream = await navigator.mediaDevices.getUserMedia({
      video: deviceId ? { ...size, deviceId: { exact: deviceId } } : size, audio: false });
  } catch (err) {
    if (deviceId && err.name === "OverconstrainedError") {
      cameraStatus("That camera is not available. Choose another camera.", true);
      return;
    }
    cameraStatus(err.name === "NotAllowedError" ? "Allow camera access for this page, then try again."
      : `The camera is not available: ${err.message}`, true);
    return;
  }
  if (!$("#camera-dialog").open) return stopCamera();
  const select = $("#camera-device");
  if (!deviceId) {
    // The first stream only grants permission so the list can show camera names; you choose each time.
    const cameras = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput");
    stopCamera();
    select.innerHTML = '<option value="">Choose a camera</option>' + cameras.map((d, k) =>
      `<option value="${escapeHtml(d.deviceId)}">${escapeHtml(d.label || `Camera ${k + 1}`)}</option>`).join("");
    select.value = "";
    select.disabled = false;
    cameraStatus("Choose the camera that points at the lead light.");
    return;
  }
  $("#camera-video").srcObject = camera.stream;
  cameraStatus("Point the camera at the lead light. Keep it tight in the frame, with the room dark.");
  select.disabled = false;
  $("#camera-start").disabled = false;
  updateBulkStart();
}

function stopCamera() {
  camera.stream?.getTracks().forEach((track) => track.stop());
  camera.stream = null;
  $("#camera-video").srcObject = null;
}

function closeCamera() {
  camera.cancelled = true;
  clearInterval(camera.timer);
  if (camera.recorder?.state === "recording") camera.recorder.stop();
  stopCamera();
  camera.bulk = null;
  camera.review = null;
  $("#camera-review .camera-rows").innerHTML = "";
  if ($("#camera-dialog").open) $("#camera-dialog").close();
}

// Plays the item and records it. Returns a video file, or null if the capture was stopped.
async function recordClip(index, label) {
  const type = CAPTURE_TYPES.find((t) => MediaRecorder.isTypeSupported(t));
  if (!type) throw new Error("This browser can't record video.");
  cameraStatus(`${label}: starting the scene…`);
  if (!await command("goto", { index })) throw new Error("Could not start the scene. Check the connection and try again.");
  await new Promise((resolve) => setTimeout(resolve, CAPTURE_START_DELAY_MS));
  if (camera.cancelled || camera.bulk?.stopped || !camera.stream) return null;
  const chunks = [];
  const recorder = new MediaRecorder(camera.stream, { mimeType: type, videoBitsPerSecond: 2_500_000 });
  camera.recorder = recorder;
  recorder.addEventListener("dataavailable", (e) => { if (e.data.size) chunks.push(e.data); });
  const stopped = new Promise((resolve) => recorder.addEventListener("stop", resolve));
  recorder.start(1000);
  const end = Date.now() + CAPTURE_SECONDS * 1000;
  const tick = () => {
    const left = Math.ceil((end - Date.now()) / 1000);
    if (left > 0) cameraStatus(`${label}: recording, ${left} s left. Keep the camera still.`);
    else if (recorder.state === "recording") recorder.stop();
  };
  tick();
  camera.timer = setInterval(tick, 250);
  await stopped;
  clearInterval(camera.timer);
  camera.recorder = null;
  if (camera.cancelled || camera.bulk?.stopped) return null;
  return new File(chunks, `camera.${type.startsWith("video/mp4") ? "mp4" : "webm"}`, { type });
}

async function recordCamera() {
  const draft = camera.draft;
  if (editing !== draft || !camera.stream) {
    cameraStatus("Open the item's editor again, then try again.", true);
    return;
  }
  const item = group()?.playlist[draft.index];
  $("#camera-start").disabled = $("#camera-device").disabled = true;
  try {
    const file = await recordClip(draft.index, "Capture");
    if (!file) return;
    cameraStatus("Analyzing…");
    const { video, ...timeline } = await analyzeClip(file, undefined, item?.name || "capture");
    if (camera.cancelled || editing !== draft) return;
    stopCamera();
    $("#camera-video").hidden = true;
    showCaptureReview([{ name: item?.name || "Capture", oldColors: [...draft.colors], timeline, video }],
      "Use these colors", false);
  } catch (err) {
    cameraStatus(err.message, true);
    $("#camera-start").disabled = !camera.stream;
    $("#camera-device").disabled = false;
  }
}

function applySingleReview() {
  const draft = camera.draft;
  const result = camera.review?.results[0];
  if (!result || editing !== draft) {
    cameraStatus("Open the item's editor again, then try again.", true);
    return;
  }
  draft.colors = [...captureColors(result)];
  draft.timeline = result.timeline;
  draft.position = 0;
  draft.previewStart = null;
  draft.motionStatus = `${result.timeline.cues.length} color cues ready. Preview or edit them, then select Save.`;
  draft.motionError = false;
  closeCamera();
  buildEditor();
}

// Analyze the videos saved by an earlier capture again, without the camera or the lights.
async function reviewSavedCaptures() {
  const bulk = camera.bulk;
  const g = group();
  const picks = bulkPicks();
  if (!bulk || !g || !picks.length) return;
  stopCamera();
  $("#camera-items").disabled = true;
  $("#camera-mode").hidden = $("#camera-start").hidden = true;
  for (const [k, index] of picks.entries()) {
    const item = g.playlist[index];
    if (camera.cancelled || camera.bulk !== bulk) return;
    cameraStatus(`Item ${k + 1} of ${picks.length}: analyzing the saved video of ${item.name}…`);
    const result = { name: item.name, kind: item.kind, value: item.value, oldColors: [...item.colors] };
    bulk.results.push(result);
    try {
      const response = await fetch(`/api/captures/analyze?save=${encodeURIComponent(item.name)}`, { method: "POST" });
      const { video, error, ...timeline } = await response.json();
      if (!response.ok) throw new Error(error || `Analysis failed (${response.status}).`);
      result.timeline = timeline;
      result.video = video;
    } catch (err) {
      result.error = err.message;
    }
  }
  if (camera.cancelled || camera.bulk !== bulk) return;
  const ready = bulk.results.filter((r) => r.timeline).length;
  showCaptureReview(bulk.results, "Save selected", true);
  cameraStatus(`${ready} of ${bulk.results.length} saved videos ready. Clear any item you want to keep as it is.`,
    !ready);
}

async function runBulkCapture() {
  const bulk = camera.bulk;
  const g = group();
  const picks = bulkPicks();
  if (!bulk || !g || !picks.length || !camera.stream) return;
  const returnTo = g.status !== "idle" ? g.index : null;
  $("#camera-items").disabled = $("#camera-device").disabled = true;
  $("#camera-start").hidden = $("#camera-mode").hidden = true;
  $("#camera-stop").hidden = false;
  $("#camera-stop").disabled = false;
  // One item at a time: record, analyze, and save the clip on the Mac, then let the browser
  // free it before the next item records.
  try {
    for (const [k, index] of picks.entries()) {
      const item = group()?.playlist[index];
      if (!item || bulk.stopped || camera.cancelled) break;
      const label = `Item ${k + 1} of ${picks.length}: ${item.name}`;
      let file = await recordClip(index, label);
      if (!file) break;
      const result = { name: item.name, kind: item.kind, value: item.value, oldColors: [...item.colors] };
      bulk.results.push(result);
      cameraStatus(`${label}: analyzing…`);
      try {
        const { video, ...timeline } = await analyzeClip(file, undefined, item.name);
        result.timeline = timeline;
        result.video = video;
      } catch (err) {
        result.error = err.message;
      }
      file = null;
    }
  } catch (err) {
    cameraStatus(err.message, true);
  }
  if (camera.cancelled) return;
  $("#camera-stop").disabled = true;
  stopCamera();
  $("#camera-video").hidden = true;
  if (returnTo != null && group()?.id === bulk.groupId) await command("goto", { index: returnTo });
  if (camera.bulk === bulk) {
    const ready = bulk.results.filter((r) => r.timeline).length;
    showCaptureReview(bulk.results, "Save selected", true);
    cameraStatus(bulk.results.length
      ? `${ready} of ${bulk.results.length} captures ready. Clear any item you want to keep as it is.`
      : "Nothing was captured.", !ready && !!bulk.results.length);
  }
}

// The review starts with the automatic colors; the user can remove, change, or pick colors.
// With no colors left, the automatic colors are used. The LAN playback timeline stays as recorded.
const autoColors = (r) => r.timeline.palette.slice(0, AUTO_COLORS);
const captureColors = (r) => r.colors.length ? r.colors : autoColors(r);

function showCaptureReview(results, startText, choose) {
  camera.review = { results };
  $("#camera-items").hidden = $("#camera-stop").hidden = $("#camera-field").hidden = $("#camera-mode").hidden = true;
  $("#camera-dialog").classList.add("reviewing");
  const rows = $("#camera-review .camera-rows");
  rows.innerHTML = results.map((r, k) => r.timeline
    ? `<div class="camera-capture"><label class="camera-row">
        <input type="checkbox" value="${k}" checked ${choose ? "" : "hidden"}>
        <span class="name">${escapeHtml(r.name)}</span>${swatches(r.oldColors)}<span class="arrow">→</span>
        <span class="new-colors"></span><span class="source"></span></label></div>`
    : `<div class="camera-row failed"><input type="checkbox" disabled>
        <span class="name">${escapeHtml(r.name)}</span><span class="note">${escapeHtml(r.error || "Not analyzed")}</span></div>`).join("");
  rows.querySelectorAll(".camera-capture").forEach((row) => {
    const result = results[Number(row.querySelector("input").value)];
    result.colors = autoColors(result);
    result.edited = false;
    const showColors = (edited = true) => {
      result.edited = result.edited || edited;
      row.querySelector(".new-colors").innerHTML = swatches(captureColors(result));
      row.querySelector(".source").textContent = result.edited && result.colors.length ? "Edited" : "Automatic";
    };
    showColors(false);
    if (result.video) row.append(colorPicker(result.video, result.colors, showColors));
  });
  $("#camera-review").hidden = false;
  cameraStatus(results.some((r) => r.video)
    ? "Remove wrong colors with ×. To add a color, pause the video, select Pick colors, and click a light."
    : "Check the new colors.");
  $("#camera-start").hidden = false;
  $("#camera-start").textContent = startText;
  $("#camera-start").disabled = !results.some((r) => r.timeline);
}

/* ---------- color picker on a video ---------- */
// Click the paused video to add the color under the pointer to `colors`. The color is the
// average of the lit pixels near the pointer, at full brightness, like the automatic colors.
const PICK_RADIUS_PX = 4;
const PICK_MIN_LEVEL = 40;
const DROPPER_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.7 5.6 18.4 3.3a1 1 0 0 0-1.4 0l-3.1 3.1-1.9-1.9-1.4 1.4 1.4 1.4L3 16.3V21h4.7l9-9 1.4 1.4 1.4-1.4-1.9-1.9 3.1-3.1a1 1 0 0 0 0-1.4zM6.9 19H5v-1.9l8.4-8.4 1.9 1.9z"/></svg>';

function ledColor(px) {
  let r = 0, g = 0, b = 0, n = 0;
  for (let i = 0; i < px.length; i += 4) {
    if (Math.max(px[i], px[i + 1], px[i + 2]) < PICK_MIN_LEVEL) continue;
    r += px[i]; g += px[i + 1]; b += px[i + 2]; n += 1;
  }
  if (!n) return null;
  const top = Math.max(r, g, b);
  return "#" + [r, g, b].map((c) => Math.round((c / top) * 255).toString(16).padStart(2, "0")).join("").toUpperCase();
}

function colorPicker(src, colors, onChange) {
  const box = document.createElement("div");
  box.className = "picker";
  box.innerHTML = `<div class="picker-stage">
      <video class="capture-video" src="${escapeHtml(src)}?t=${Date.now()}" controls muted playsinline preload="metadata"></video>
      <div class="picker-overlay" hidden></div>
      <div class="picker-loupe" hidden><span class="swatch"></span><code></code></div>
    </div>
    <div class="picker-bar">
      <button type="button" class="btn btn-small picker-toggle" aria-pressed="false">${DROPPER_ICON}<span>Pick colors</span></button>
      <div class="picker-colors"></div>
      <button type="button" class="btn btn-small picker-clear">Clear</button>
      <span class="picker-hint muted small"></span>
    </div>`;
  const video = box.querySelector("video");
  const overlay = box.querySelector(".picker-overlay");
  const loupe = box.querySelector(".picker-loupe");
  const toggle = box.querySelector(".picker-toggle");
  const list = box.querySelector(".picker-colors");
  const hint = box.querySelector(".picker-hint");
  const clear = box.querySelector(".picker-clear");
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  let frameAt = null;

  const changed = () => { drawList(); onChange(); };
  function drawList() {
    list.innerHTML = "";
    colors.forEach((color, k) => {
      const chip = document.createElement("span");
      chip.className = "picked-chip";
      chip.innerHTML = `<input type="color" value="${color}" title="Change ${color}" aria-label="Color ${k + 1}">
        <button type="button" class="picked-remove" title="Remove" aria-label="Remove color ${k + 1}">×</button>`;
      const input = chip.querySelector("input");
      input.addEventListener("input", () => { colors[k] = input.value.toUpperCase(); onChange(); });
      input.addEventListener("change", changed);
      chip.querySelector("button").addEventListener("click", () => { colors.splice(k, 1); changed(); });
      list.append(chip);
    });
    clear.hidden = !colors.length;
    hint.textContent = toggle.getAttribute("aria-pressed") === "true" ? "Click a light to add its color."
      : colors.length ? "" : "No colors: the automatic colors are used.";
  }

  // Video pixel under the pointer, or null outside the picture (the video keeps its aspect ratio).
  function videoPoint(e) {
    const rect = video.getBoundingClientRect();
    const scale = Math.min(rect.width / video.videoWidth, rect.height / video.videoHeight);
    const x = (e.clientX - rect.left - (rect.width - video.videoWidth * scale) / 2) / scale;
    const y = (e.clientY - rect.top - (rect.height - video.videoHeight * scale) / 2) / scale;
    if (!(x >= 0 && y >= 0 && x < video.videoWidth && y < video.videoHeight)) return null;
    return { x: Math.floor(x), y: Math.floor(y), radius: Math.max(1, Math.round(PICK_RADIUS_PX / scale)) };
  }

  function sample(e) {
    if (video.readyState < 2 || !video.videoWidth) return undefined;
    const point = videoPoint(e);
    if (!point) return undefined;
    if (frameAt !== video.currentTime || canvas.width !== video.videoWidth) {
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      ctx.drawImage(video, 0, 0);
      frameAt = video.currentTime;
    }
    const { x, y, radius } = point;
    const left = Math.max(0, x - radius), top = Math.max(0, y - radius);
    const size = (end, start) => Math.max(1, end - start);
    return ledColor(ctx.getImageData(left, top, size(Math.min(canvas.width, x + radius + 1), left),
      size(Math.min(canvas.height, y + radius + 1), top)).data);
  }

  function setPicking(on) {
    toggle.setAttribute("aria-pressed", String(on));
    toggle.querySelector("span").textContent = on ? "Done picking" : "Pick colors";
    overlay.hidden = !on;
    loupe.hidden = true;
    if (on) video.pause();
    drawList();
    if (on && video.readyState < 2) hint.textContent = "Play the video, pause it on a frame, then click a light.";
  }

  toggle.addEventListener("click", () => setPicking(toggle.getAttribute("aria-pressed") !== "true"));
  clear.addEventListener("click", () => { colors.length = 0; changed(); });
  video.addEventListener("play", () => { if (!overlay.hidden) setPicking(false); });
  overlay.addEventListener("pointermove", (e) => {
    const color = sample(e);
    loupe.hidden = color === undefined;
    if (loupe.hidden) return;
    const stage = overlay.getBoundingClientRect();
    loupe.style.left = `${e.clientX - stage.left + 14}px`;
    loupe.style.top = `${e.clientY - stage.top + 14}px`;
    loupe.querySelector(".swatch").style.background = color || "transparent";
    loupe.querySelector("code").textContent = color || "Too dark";
  });
  overlay.addEventListener("pointerleave", () => { loupe.hidden = true; });
  overlay.addEventListener("click", (e) => {
    const color = sample(e);
    if (!color) return;
    colors.push(color);
    changed();
  });
  drawList();
  return box;
}

async function saveBulkReview() {
  const bulk = camera.bulk;
  const g = group();
  if (!bulk || !g || g.id !== bulk.groupId) return;
  const playlist = clonePlaylist(g);
  let missing = 0;
  $("#camera-review").querySelectorAll("input:checked").forEach((box) => {
    const result = bulk.results[Number(box.value)];
    const item = playlist.find((p) => p.kind === result.kind && p.value === result.value);
    if (!item) { missing += 1; return; }
    item.colors = [...captureColors(result)];
    item.timeline = result.timeline;
  });
  if (busy) {
    cameraStatus("The app is busy with another request. Select Save selected again.", true);
    return;
  }
  $("#camera-start").disabled = true;
  cameraStatus("Saving…");
  if (await act(groupPath(), { playlist }, { onError: (message) => cameraStatus(`Not saved: ${message}`, true) })) {
    closeCamera();
    if (missing) alert(`${missing} item${missing === 1 ? " was" : "s were"} removed from the playlist and not saved.`);
  } else {
    $("#camera-start").disabled = false;
  }
}

$("#camera-device").addEventListener("change", (e) => {
  $("#camera-start").disabled = true;
  if (e.target.value) startCamera(e.target.value);
  else stopCamera();
});
$("#camera-items").addEventListener("change", updateBulkStart);
$("#camera-mode").addEventListener("click", (e) => {
  const mode = e.target.closest("button")?.dataset.mode;
  if (mode) setBulkMode(mode);
});
$("#camera-start").addEventListener("click", () => {
  if (camera.review) camera.bulk ? saveBulkReview() : applySingleReview();
  else if (camera.bulk) camera.bulk.mode === "saved" ? reviewSavedCaptures() : runBulkCapture();
  else recordCamera();
});
$("#camera-stop").addEventListener("click", () => {
  if (!camera.bulk) return;
  camera.bulk.stopped = true;
  $("#camera-stop").disabled = true;
  if (camera.recorder?.state === "recording") camera.recorder.stop();
});
$("#btn-capture-all").addEventListener("click", openBulkCapture);
document.querySelectorAll(".camera-close").forEach((b) => b.addEventListener("click", closeCamera));
$("#camera-dialog").addEventListener("close", closeCamera);
function buildMotionEditor(editor, draft) {
  if (!data.animation_prototype) return null;
  const panel = editor.querySelector(".motion-editor");
  const input = panel.querySelector(".motion-input");
  const upload = panel.querySelector(".act-motion");
  const status = panel.querySelector(".motion-status");
  const content = panel.querySelector(".motion-content");
  panel.hidden = false;
  panel.open = !!(draft.timelineOpen || draft.analysis || draft.motionStatus);
  panel.addEventListener("toggle", () => { draft.timelineOpen = panel.open; });
  const timeline = draft.timeline;
  const state = panel.querySelector(".motion-state");
  state.textContent = timeline ? "" : "· None";
  content.hidden = !timeline;
  status.hidden = !draft.motionStatus;
  status.textContent = draft.motionStatus || "";
  status.classList.toggle("error", !!draft.motionError);
  const cameraButton = panel.querySelector(".act-camera");
  // Camera capture starts a saved playlist item by index.
  cameraButton.hidden = draft.index === null || !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined";
  upload.disabled = cameraButton.disabled = !!draft.analysis;
  upload.addEventListener("click", () => input.click());
  cameraButton.addEventListener("click", () => openCamera(draft));
  const analyzeFile = (file) => analyzeMotion(draft, file);
  input.addEventListener("change", () => analyzeFile(input.files[0]));
  if (!timeline) return analyzeFile;

  const slider = panel.querySelector(".motion-position");
  const preview = panel.querySelector(".act-preview");
  const timer = panel.querySelector(".motion-time");
  const toggle = panel.querySelector(".motion-lan");
  const note = panel.querySelector(".motion-note");
  slider.max = timeline.duration_ms - 1;
  toggle.checked = !!draft.lanPlayback;
  const updateState = () => {
    const g = group();
    if (!g || !panel.isConnected) return;
    const users = timelineFollowers(g, draft);
    const length = `· ${Math.round(timeline.duration_ms / 1000)} s`;
    note.hidden = !g.followers.length || users.length === g.followers.length;
    const message = !users.length
      ? "All followers use effects or scenes. Select Fixed colors for a follower to let it play this timeline."
      : `${draft.lanPlayback ? "Plays" : "If enabled, plays"} only on ${users.map((f) => f.name).join(", ")}. Other followers use effects or scenes.`;
    if (note.textContent !== message) note.textContent = message;
    const summary = !draft.lanPlayback ? `${length}, preview only`
      : !users.length ? `${length}, not used` : `${length}, plays on ${users.length} of ${g.followers.length} followers`;
    if (state.textContent !== summary) state.textContent = summary;
  };
  toggle.addEventListener("change", () => { draft.lanPlayback = toggle.checked; updateState(); });
  editor.addEventListener("followerchange", updateState);
  updateState();
  panel.querySelector(".act-clear-motion").addEventListener("click", () => {
    draft.timeline = null;
    draft.lanPlayback = false;
    draft.previewStart = null;
    draft.motionStatus = "";
    buildEditor();
  });
  const colors = panel.querySelector(".motion-colors");
  let cue;
  let nextFrame;
  function pause() {
    draft.previewStart = null;
    if (nextFrame != null) cancelAnimationFrame(nextFrame);
    nextFrame = null;
    preview.textContent = "Preview";
  }
  const inputs = ["Whole light", "Left", "Center", "Right"].map((name, k) => {
    const label = document.createElement("label");
    label.className = "color-chip";
    const picker = document.createElement("input");
    picker.type = "color";
    picker.setAttribute("aria-label", name);
    picker.addEventListener("pointerdown", pause);
    picker.addEventListener("focus", pause);
    picker.addEventListener("input", () => {
      pause();
      cue.colors[k] = picker.value.toUpperCase();
    });
    label.append(picker, name);
    colors.append(label);
    return picker;
  });
  function draw() {
    slider.value = draft.position;
    cue = timeline.cues.findLast((entry) => entry.at_ms <= draft.position) || timeline.cues[0];
    timer.textContent = `${(draft.position / 1000).toFixed(2)} / ${(timeline.duration_ms / 1000).toFixed(2)} s`;
    slider.setAttribute("aria-valuetext", `${(draft.position / 1000).toFixed(2)} seconds`);
    inputs.forEach((input, k) => { input.value = cue.colors[k]; });
  }
  function animate(now) {
    if (!panel.isConnected || editing !== draft || draft.previewStart == null) return;
    draft.position = Math.max(0, Math.floor(now - draft.previewStart)) % timeline.duration_ms;
    draw();
    nextFrame = requestAnimationFrame(animate);
  }
  slider.addEventListener("input", () => {
    pause();
    draft.position = Number(slider.value);
    draw();
  });
  preview.addEventListener("click", () => {
    if (draft.previewStart != null) return pause();
    draft.previewStart = performance.now() - draft.position;
    preview.textContent = "Pause preview";
    nextFrame = requestAnimationFrame(animate);
  });
  if (draft.previewStart != null) {
    preview.textContent = "Pause preview";
    nextFrame = requestAnimationFrame(animate);
  }
  draw();
  return analyzeFile;
}

/* ---------- colors from a photo ---------- */
const MAX_COLORS = 6;
const HUE_BINS = 24; // 15° each

function rgbToHsv(r, g, b) {
  const max = Math.max(r, g, b), min = Math.min(r, g, b), d = max - min;
  let h = 0;
  if (d) {
    if (max === r) h = ((g - b) / d) % 6;
    else if (max === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    h = (h * 60 + 360) % 360;
  }
  return [h, max ? d / max : 0, max / 255];
}

function hsvToHex(h, s, v) {
  const f = (n) => {
    const k = (n + h / 60) % 6;
    return Math.round(255 * (v - v * s * Math.max(0, Math.min(k, 4 - k, 1))));
  };
  return "#" + [f(5), f(3), f(1)].map((x) => x.toString(16).padStart(2, "0")).join("").toUpperCase();
}

// Finds the main light colors. Dark background and dull pixels are skipped, and
// each color is set to full brightness because LEDs show colors at full brightness.
function extractColors(img) {
  const scale = Math.min(1, 240 / Math.max(img.naturalWidth, img.naturalHeight));
  const w = Math.max(1, Math.round(img.naturalWidth * scale));
  const h = Math.max(1, Math.round(img.naturalHeight * scale));
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(img, 0, 0, w, h);
  const px = ctx.getImageData(0, 0, w, h).data;

  const bins = Array.from({ length: HUE_BINS }, () => ({ w: 0, x: 0, y: 0, s: 0 }));
  const white = { w: 0, r: 0, g: 0, b: 0 };
  let total = 0;
  for (let i = 0; i < px.length; i += 4) {
    const [r, g, b] = [px[i], px[i + 1], px[i + 2]];
    const [hue, sat, val] = rgbToHsv(r, g, b);
    if (val < 0.3) continue;
    if (sat < 0.2) {
      if (val < 0.75) continue;
      const wt = val * 0.5;
      white.w += wt; white.r += r * wt; white.g += g * wt; white.b += b * wt;
      total += wt;
      continue;
    }
    if (sat < 0.3) continue;
    const wt = sat * val;
    const bin = bins[Math.floor(hue / (360 / HUE_BINS)) % HUE_BINS];
    const rad = (hue * Math.PI) / 180;
    bin.w += wt; bin.x += Math.cos(rad) * wt; bin.y += Math.sin(rad) * wt; bin.s += sat * wt;
    total += wt;
  }
  if (!total) return [];

  // Merge each local peak with its neighbors so one color doesn't fill 2 slots.
  const found = [];
  bins.forEach((bin, i) => {
    const prev = bins[(i + HUE_BINS - 1) % HUE_BINS];
    const next = bins[(i + 1) % HUE_BINS];
    if (!bin.w || bin.w < prev.w || bin.w < next.w || (bin.w === prev.w && i > 0)) return;
    const parts = [prev, bin, next];
    const sum = parts.reduce((a, p) => ({ w: a.w + p.w, x: a.x + p.x, y: a.y + p.y, s: a.s + p.s }), { w: 0, x: 0, y: 0, s: 0 });
    const hue = ((Math.atan2(sum.y, sum.x) * 180) / Math.PI + 360) % 360;
    const sat = Math.min(1, (sum.s / sum.w) * 1.15);
    found.push({ weight: sum.w, hex: hsvToHex(hue, Math.max(sat, 0.45), 1) });
  });
  if (white.w) {
    const m = Math.max(white.r, white.g, white.b) / white.w || 1;
    const hex = "#" + [white.r, white.g, white.b].map((c) => Math.round(((c / white.w) / m) * 255).toString(16).padStart(2, "0")).join("").toUpperCase();
    found.push({ weight: white.w, hex });
  }
  return found
    .filter((c) => c.weight / total >= 0.03)
    .sort((a, b) => b.weight - a.weight)
    .slice(0, MAX_COLORS)
    .map((c) => c.hex);
}

function loadImage(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => resolve({ img, url });
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("This browser can't open that image. Use a JPEG or PNG photo."));
    };
    img.src = url;
  });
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

function renderEvents(g) {
  const events = $("#events");
  const key = JSON.stringify(g.events);
  if (events.dataset.key === key) return;
  events.dataset.key = key;
  const errors = g.events.filter((e) => e.level === "error").length;
  $("#activity-errors").hidden = !errors;
  $("#activity-errors").textContent = `${errors} recent error${errors === 1 ? "" : "s"}`;
  events.innerHTML = g.events.map((e) => {
    const t = new Date(e.time * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" });
    return `<li><time>${t}</time><span class="${e.level === "error" ? "error" : ""}">${escapeHtml(e.text)}</span></li>`;
  }).join("") || "<li>No activity yet.</li>";
}

function tick() {
  const g = group();
  if (!g || !connected) return;
  $("#followers").querySelectorAll('[data-preview-effect="mix"], [data-preview-effect="blocks-mix"]').forEach(updatePalettePreview);
  let remaining = g.remaining;
  if (remaining != null && g.status === "playing") {
    remaining = Math.max(0, remaining - (performance.now() - receivedAt) / 1000);
  }
  const total = g.length || g.step_seconds;
  const active = g.status !== "idle" && remaining != null;
  $("#remaining").textContent = active ? `${fmt(remaining)} left` : "—";
  $("#elapsed").textContent = active ? fmt(Math.min(total, total - remaining)) : "—";
  $("#progress-bar").style.width = active ? `${Math.min(100, ((total - remaining) / total) * 100)}%` : "0%";
}

/* ---------- group dialog ---------- */
function openGroupDialog(groupId) {
  $(".group-options").open = false;
  if (!canDiscardEdits()) return;
  if (editing) closeEditor();
  if (group()) $(".group-options summary").focus({ preventScroll: true });
  dialogGroupId = groupId;
  const g = groupId ? data.groups.find((x) => x.id === groupId) : null;
  $("#dialog-title").textContent = g ? `Edit ${g.name}` : "New group";
  $("#btn-save-group").textContent = g ? "Save" : "Create group";
  $("#btn-delete-group").hidden = !g;
  $("#dialog-error").hidden = true;
  $("#group-name").value = g ? g.name : "";

  const available = (d) => !d.group || d.group === groupId;
  const leaders = data.devices.filter((d) => d.can_lead);
  const leaderSel = $("#group-leader");
  leaderSel.innerHTML = `<option value="">Pick a light…</option>` + leaders.map((d) =>
    `<option value="${escapeHtml(d.id)}" ${available(d) ? "" : "disabled"}>${escapeHtml(d.name)}${available(d) ? "" : " — in another group"}</option>`).join("");
  leaderSel.value = g ? g.leader.id : "";

  const selected = new Set(g ? g.followers.map((f) => f.id) : []);
  const drawFollowers = () => {
    const leader = leaderSel.value;
    const groupName = (id) => (data.groups.find((x) => x.id === id) || {}).name;
    $("#group-followers").innerHTML = data.devices.filter((d) => d.can_follow && d.id !== leader).map((d) => {
      const ok = available(d);
      const meta = ok ? (d.segments ? `${d.segments} segments` : "Solid color") : `In ${escapeHtml(groupName(d.group) || "another group")}`;
      return `<label class="pick ${ok ? "" : "unavailable"}">
        <input type="checkbox" value="${escapeHtml(d.id)}" ${selected.has(d.id) ? "checked" : ""} ${ok ? "" : "disabled"}>
        <span class="pick-name">${escapeHtml(d.name)}</span>
        <span class="pick-meta">${meta}</span>
      </label>`;
    }).join("");
    $("#group-followers").querySelectorAll("input").forEach((box) =>
      box.addEventListener("change", () => (box.checked ? selected.add(box.value) : selected.delete(box.value))));
  };
  leaderSel.onchange = () => { selected.delete(leaderSel.value); drawFollowers(); };
  drawFollowers();
  $("#group-dialog").showModal();
  $("#group-name").focus();
}

$("#group-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = {
    name: $("#group-name").value.trim(),
    leader: $("#group-leader").value,
    followers: [...$("#group-followers").querySelectorAll("input:checked")].map((b) => b.value),
  };
  const err = (m) => { const el = $("#dialog-error"); el.hidden = false; el.textContent = m; };
  if (!body.name) return err("Give the group a name.");
  if (!body.leader) return err("Pick a lead light.");
  const existing = dialogGroupId && data.groups.find((x) => x.id === dialogGroupId);
  if (existing && existing.leader.id !== body.leader && existing.playlist.length &&
      !confirm("Changing the lead light removes playlist scenes that the new light doesn't have. Continue?")) return;
  const path = dialogGroupId ? `/api/groups/${encodeURIComponent(dialogGroupId)}` : "/api/groups";
  const result = await act(path, body, { onError: err });
  if (result) {
    $("#group-dialog").close();
    feedback(dialogGroupId ? "Group saved." : "Group created.");
  }
});

$("#btn-delete-group").addEventListener("click", async () => {
  const g = data.groups.find((x) => x.id === dialogGroupId);
  if (!g || !confirm(`Delete the ${g.name} group? Its lights stay as they are now.`)) return;
  const result = await act(`/api/groups/${encodeURIComponent(g.id)}/delete`, {}, {
    onError: (m) => { const el = $("#dialog-error"); el.hidden = false; el.textContent = m; },
  });
  if (result) {
    $("#group-dialog").close();
    feedback("Group deleted.");
  }
});
document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => $("#group-dialog").close()));

/* ---------- events ---------- */

function setConnected(online) {
  if (!online) cancelRowDrag();
  const reconnecting = online && !connected && data;
  connected = online;
  $("#connection").hidden = online;
  $("#dashboard").disabled = !online;
  $(".group-options").inert = !online;
  for (const dialog of document.querySelectorAll("dialog")) {
    const warning = dialog.querySelector(".offline-message");
    if (!online && !warning) {
      const el = document.createElement("div");
      el.className = "offline-message notice error";
      el.setAttribute("role", "alert");
      el.textContent = "Disconnected. Waiting to reconnect…";
      dialog.querySelector(".dialog-head").after(el);
    } else if (online) warning?.remove();
  }
  $("#btn-save-group").disabled = $("#btn-delete-group").disabled = !online;
  $("#camera-start").inert = !online;
  if (editing) updateEditor(group());
  if (reconnecting) {
    feedback("Reconnected.");
    if ($("#follower-defaults select:disabled")) $("#follower-defaults").dataset.key = "";
    if (editing && $(".editor .follower-choice select:disabled")) buildEditor();
  }
}

async function poll() {
  const version = requestVersion;
  try {
    if (busy) return;
    const next = await api("/api/state", undefined, AbortSignal.timeout(10000));
    if (version !== requestVersion) return;
    if (!connected) setConnected(true);
    apply(next);
  } catch (err) {
    if (version !== requestVersion) return;
    if (connected || $("#connection").hidden) console.error("Cannot refresh the light show:", err);
    setConnected(false);
  } finally {
    setTimeout(poll, group()?.animation?.targets.length ? 300 : 1500);
  }
}

$("#btn-main").addEventListener("click", () => {
  const g = group();
  if (g) command(g.status === "playing" ? "pause" : g.status === "paused" ? "resume" : "start");
});
$("#scene-name").addEventListener("change", async (e) => {
  if (!group() || e.target.value === "") return;
  const choice = { groupId: selectedId, index: Number(e.target.value) };
  pendingScene = choice;
  renderScenePicker(group());
  await command("goto", { index: choice.index });
  if (pendingScene === choice) pendingScene = null;
  if (group()) renderScenePicker(group());
});
$("#btn-prev").addEventListener("click", () => command("prev"));
$("#btn-next").addEventListener("click", () => command("next"));
$("#btn-stop").addEventListener("click", () => command("stop"));
$("#duration").addEventListener("change", (e) => saveSetting({ step_seconds: Number(e.target.value) }));
$("#follow").addEventListener("change", (e) => saveSetting({ follow_schedule: e.target.checked }));
function togglePanel(button, open) {
  const panel = document.getElementById(button.getAttribute("aria-controls"));
  panel.hidden = !open;
  button.setAttribute("aria-expanded", String(open));
}
$("#btn-details").addEventListener("click", (e) => {
  const open = $("#preview-details").hidden;
  togglePanel(e.currentTarget, open);
  e.currentTarget.textContent = open ? "Hide details" : "Details";
});
$("#btn-add-scene").addEventListener("click", (e) => {
  const open = $("#add-panel").hidden;
  togglePanel(e.currentTarget, open);
  if (open) $("#add-scene").focus();
});
function closeAddPanel() {
  togglePanel($("#btn-add-scene"), false);
  $("#btn-add-scene").focus();
}
$("#btn-cancel-add").addEventListener("click", closeAddPanel);
$("#btn-add").addEventListener("click", async () => {
  const g = group();
  const scenes = await scenesFor(g.leader.id);
  const scene = scenes[Number($("#add-scene").value)];
  if (!scene || selectedId !== g.id) return;
  if (g.playlist.some((p) => sceneKey(p) === sceneKey(scene)) &&
      !confirm(`${scene.name} is already in the playlist. Add it again?`)) {
    $("#add-scene").focus();
    return;
  }
  closeAddPanel();
  openEditor({ kind: scene.kind, name: scene.name, value: scene.value, enabled: true, colors: ["#FF0000", "#FFF0E0"] });
});
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const toggle = $("#theme-toggle");
  toggle.setAttribute("aria-checked", String(theme === "dark"));
  toggle.title = theme === "dark" ? "Switch to light mode" : "Switch to dark mode";
  $('meta[name="theme-color"]').content = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
}
applyTheme(document.documentElement.dataset.theme === "light" ? "light" : "dark");
$("#theme-toggle").addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(theme);
  try { localStorage.setItem("theme", theme); } catch { /* The choice lasts until the page reloads. */ }
});
$("#btn-new-group").addEventListener("click", () => openGroupDialog(null));
$("#btn-empty-new").addEventListener("click", () => openGroupDialog(null));
$("#btn-edit-group").addEventListener("click", () => openGroupDialog(selectedId));
document.addEventListener("click", (e) => {
  if (!e.target.closest(".group-options")) $(".group-options").open = false;
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || $("dialog[open]")) return;
  if (rowDrag) return cancelRowDrag();
  if ($(".group-options").open) {
    $(".group-options").open = false;
    $(".group-options summary").focus();
  } else if (e.target.closest("#add-panel")) {
    closeAddPanel();
  }
});
window.addEventListener("beforeunload", (e) => {
  if (!hasUnsavedEdits()) return;
  e.preventDefault();
  e.returnValue = true;
});
window.addEventListener("hashchange", () => {
  const id = decodeURIComponent(location.hash.slice(1));
  if (id === selectedId || !data?.groups.length) return;
  if (!canDiscardEdits()) {
    history.replaceState(null, "", `#${encodeURIComponent(selectedId)}`);
    return;
  }
  selectGroup(data.groups.some((g) => g.id === id) ? id : data.groups[0].id, true);
  render();
});

poll();
setInterval(tick, 250);

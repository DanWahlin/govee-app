import { $, feedback, fmt, escapeHtml, showNotice, lengthOptions, togglePanel } from "./js/ui.js";
import { data, receivedAt, selectedId, editing, connected, group, setSelection, setOnline, setSnapshot } from "./js/state.js";
import { act, api, command, busy, requestVersion, connectApi } from "./js/api.js";
import { renderLights, updatePreview } from "./js/light-preview.js";
import { renderPlaylist, cancelRowDrag, rowDrag, closeAddPanel } from "./js/playlist.js";
import { updateEditor, buildEditor, canDiscardEdits, hasUnsavedEdits, discardEditor } from "./js/scene-editor.js";
import { renderFollowerDefaults } from "./js/followers.js";
import { renderLightDetails } from "./js/lights.js";
import { renderPlaylistPicker } from "./js/playlists.js";
import "./js/groups.js";
import "./js/theme.js";
import "./js/diy-gif.js";

const STATUS_TEXT = { playing: "Playing", paused: "Paused", idle: "Stopped" };
let pendingScene = null;

const canPlay = (g) => g.playlist.some((item) => item.enabled);

/* ---------- render ---------- */
function apply(next) {
  setSnapshot(next);
  if (next.created) selectGroup(next.created);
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
    setSelection(id);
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
  $("#upgrade-notice").hidden = !g || !!g.playlists;
  $(".playlist").inert = !!g && !g.playlists;
  $(".settings").inert = $(".lights").inert = $(".playlist").inert;
  $(".group-options").inert = $("#all-groups").inert = $(".playlist").inert;
  $(".tabs-bar").hidden = !g;
  $("#empty").hidden = !!g;
  $("#group-view").hidden = !g;
  if (!g) return;

  const active = g.status !== "idle";
  const status = $("#status");
  const statusText = g.error ? "Error" : g.status === "playing" ? "Now playing" : STATUS_TEXT[g.status];
  status.className = `status ${g.error ? "error" : g.status}`;
  if (status.textContent !== statusText) status.textContent = statusText;

  renderScenePicker(g);
  const playable = canPlay(g);
  $("#next-up").textContent = active ? (g.next != null && g.next !== g.index ? `Next: ${g.playlist[g.next].name}` : "")
    : !playable ? "Add or turn on a scene in the playlist."
    : g.follow_schedule ? "Starts when the lead light next turns on." : "Select a scene or start the show.";

  $("#btn-main span").textContent = g.status === "playing" ? "Pause" : g.status === "paused" ? "Resume" : "Start show";
  $("#btn-main path").setAttribute("d", g.status === "playing" ? "M6 4.5h4.2v15H6zm7.8 0H18v15h-4.2z" : "M7 4v16l13-8z");
  $("#btn-prev").disabled = $("#btn-next").disabled = !playable;
  $("#btn-main").disabled = !playable && !active;
  $("#btn-stop").disabled = !canTurnOff(g);

  if (g.waiting) showNotice(`Waiting ${Math.ceil(g.waiting)}s for Govee's rate limit…`);
  else if (g.error) showNotice(g.error, true);
  else showNotice("");

  const duration = $("#duration");
  if (document.activeElement !== duration) {
    duration.innerHTML = lengthOptions(g.step_seconds);
    duration.value = String(g.step_seconds);
  }
  $("#follow").checked = g.follow_schedule;
  $("#shuffle").checked = !!g.shuffle;

  renderLights(g);
  renderPlaylistPicker(g);
  renderPlaylist(g);
  if (editing) updateEditor(g);
  renderEvents(g);
  renderFollowerDefaults(g);
  renderLightDetails(g);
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
  $("#scene-title").textContent = g.playlist[picker.value]?.name || "Nothing playing";
}

const canTurnOff = (g) => g.status !== "idle" || g.leader.power === 1;

function renderTabs() {
  $("#all-groups").hidden = data.groups.length < 2;
  $("#btn-start-all").disabled = !data.groups.some((g) => g.status !== "playing" && canPlay(g));
  $("#btn-pause-all").disabled = !data.groups.some((g) => g.status === "playing");
  $("#btn-stop-all").disabled = !data.groups.some(canTurnOff);
  const tabs = $("#tabs");
  const key = JSON.stringify(data.groups.map((g) => [g.id, g.name, g.status]) .concat([selectedId]));
  if (tabs.dataset.key === key) return;
  tabs.dataset.key = key;
  tabs.innerHTML = "";
  data.groups.forEach((g) => {
    const b = document.createElement("button");
    b.className = "tab";
    b.setAttribute("aria-pressed", String(g.id === selectedId));
    b.innerHTML = `<i class="dot ${g.status === "playing" ? "on" : g.status === "paused" ? "paused" : ""}"></i><span>${escapeHtml(g.name)}</span> <span class="tab-status">${STATUS_TEXT[g.status]}</span>`;
    b.addEventListener("click", () => {
      if (g.id === selectedId || !canDiscardEdits()) return;
      selectGroup(g.id);
      render();
      $('#tabs [aria-pressed="true"]').focus();
    });
    tabs.appendChild(b);
  });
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
  $("#followers").querySelectorAll("[data-preview-effect]").forEach(updatePreview);
  let remaining = g.remaining;
  if (remaining != null && g.status === "playing") {
    remaining = Math.max(0, remaining - (performance.now() - receivedAt) / 1000);
  }
  const total = g.length || g.step_seconds;
  const active = g.status !== "idle" && remaining != null;
  $("#remaining").textContent = active ? `${fmt(remaining)} left` : "";
  $("#elapsed").textContent = active ? fmt(Math.max(0, total - remaining)) : "";
  $("#progress-bar").style.width = active ? `${Math.max(0, ((total - remaining) / total) * 100)}%` : "0%";
}

/* ---------- events ---------- */

function setConnected(online) {
  if (!online) cancelRowDrag();
  const reconnecting = online && !connected && data;
  setOnline(online);
  $("#connection").hidden = online;
  $("#dashboard").disabled = !online;
  $("#all-groups").inert = $(".group-options").inert = !online;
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
  $("#btn-save-playlist").disabled = $("#btn-delete-playlist").disabled = !online;
  $("#camera-start").inert = !online;
  if (editing) updateEditor(group());
  if (reconnecting) {
    feedback("Reconnected.");
    for (const slot of document.querySelectorAll("#followers .follower-default:has(select:disabled)")) slot.dataset.key = "";
    if (editing && $(".editor .follower-choice select:disabled")) buildEditor();
  }
}

async function poll() {
  const version = requestVersion;
  try {
    if (busy) return;
    const headers = data?.version ? { "X-Show-Version": data.version } : {};
    const next = await api("/api/state", undefined, AbortSignal.timeout(10000), headers);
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
  await command("goto", { item_id: group().playlist[choice.index].id, index: choice.index });
  if (pendingScene === choice) pendingScene = null;
  if (group()) renderScenePicker(group());
});
$("#btn-prev").addEventListener("click", () => command("prev"));
$("#btn-next").addEventListener("click", () => command("next"));
$("#btn-stop").addEventListener("click", () => command("stop"));

for (const [button, action, message] of [["#btn-start-all", "start", "Starting all groups."],
  ["#btn-pause-all", "pause", "Pausing all groups."], ["#btn-stop-all", "stop", "Turning off all groups."]]) {
  $(button).addEventListener("click", async () => {
    if (await act("/api/command", { action })) feedback(message);
  });
}

document.addEventListener("click", (e) => {
  for (const menu of document.querySelectorAll(".menu[open]")) if (!menu.contains(e.target)) menu.open = false;
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || $("dialog[open]")) return;
  if (rowDrag) return cancelRowDrag();
  const menu = $(".menu[open]");
  if (menu) {
    menu.open = false;
    menu.querySelector("summary").focus();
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

connectApi(apply, setConnected);
poll();
setInterval(tick, 100);

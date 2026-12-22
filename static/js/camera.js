import { $, flashError, escapeHtml, swatches } from "./ui.js";
import { selectedId, editing, group } from "./state.js";
import { api, act, command, groupPath, busy, analyzeClip } from "./api.js";
import { colorPicker } from "./colors.js";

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

function showCameraDialog(title, startText) {
  camera.cancelled = false;
  camera.review = null;
  $("#camera-dialog").classList.remove("reviewing");
  $("#camera-title").textContent = title;
  $("#camera-start").textContent = startText;
  $("#camera-start").hidden = false;
  $("#camera-stop").hidden = $("#camera-review").hidden = true;
  $("#camera-start").disabled = $("#camera-device").disabled = true;
  $("#camera-dialog").showModal();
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

export function openCamera(draft, onApply) {
  camera.onApply = onApply;
  camera.draft = draft;
  camera.bulk = null;
  $("#camera-items").hidden = $("#camera-mode").hidden = true;
  $("#camera-device").innerHTML = "";
  showCameraDialog("Capture from camera", `Play scene and record ${CAPTURE_SECONDS} s`);
  showCameraControls(true);
}

async function openBulkCapture() {
  const g = group();
  if (!g?.playlist.length || editing) return;
  camera.draft = null;
  let saved;
  try {
    saved = new Set((await api("/api/captures")).saved);
  } catch (err) {
    flashError(`Could not load saved videos: ${err.message}`);
    return;
  }
  if (g.id !== selectedId || g.revision !== group()?.revision) return flashError("Playlist changed. Try again.");
  camera.bulk = { groupId: g.id, revision: g.revision, results: [], stopped: false };
  $("#camera-items .camera-rows").innerHTML = g.playlist.map((item, i) => `<label class="camera-row">
      <input type="checkbox" value="${i}" ${item.enabled ? "checked" : ""}>
      <span class="name">${i + 1}. ${escapeHtml(item.name)}</span>
      ${saved.has(item.id) ? '<span class="tag tag-saved">Saved video</span>' : ""}
      <span class="item-colors">${swatches(item.colors)}</span></label>`).join("");
  $("#camera-items").hidden = $("#camera-mode").hidden = false;
  $("#camera-items").disabled = false;
  $("#camera-device").innerHTML = "";
  const mode = g.playlist.some((item) => saved.has(item.id)) ? "saved" : "record";
  showCameraDialog("Colors from video", "");
  setBulkMode(mode);
}

function setBulkMode(mode) {
  if (!camera.bulk || camera.bulk.mode === mode) return;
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

let cameraRequest = 0;
async function startCamera(deviceId) {
  stopCamera();
  const request = cameraRequest;
  const size = { width: { ideal: 1280 }, height: { ideal: 720 } };
  const select = $("#camera-device");
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: deviceId ? { ...size, deviceId: { exact: deviceId } } : size, audio: false });
    if (request !== cameraRequest || !$("#camera-dialog").open) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    camera.stream = stream;
    if (!deviceId) {
      const devices = await navigator.mediaDevices.enumerateDevices();
      if (request !== cameraRequest) return;
      stopCamera();
      const cameras = devices.filter((d) => d.kind === "videoinput");
      select.innerHTML = '<option value="">Choose a camera</option>' + cameras.map((d, k) =>
        `<option value="${escapeHtml(d.deviceId)}">${escapeHtml(d.label || `Camera ${k + 1}`)}</option>`).join("");
      select.disabled = false;
      cameraStatus("Choose the camera that points at the lead light.");
      return;
    }
  } catch (err) {
    if (request !== cameraRequest) return;
    stopCamera();
    if (deviceId && err.name === "OverconstrainedError") {
      cameraStatus("That camera is not available. Choose another camera.", true);
      return;
    }
    cameraStatus(err.name === "NotAllowedError" ? "Allow camera access for this page, then try again."
      : `The camera is not available: ${err.message}`, true);
    return;
  }
  $("#camera-video").srcObject = camera.stream;
  cameraStatus("Point the camera at the lead light. Keep it tight in the frame, with the room dark.");
  select.disabled = false;
  $("#camera-start").disabled = false;
  updateBulkStart();
}

function stopCamera() {
  cameraRequest++;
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
  camera.draft = null;
  camera.review = null;
  $("#camera-review .camera-rows").innerHTML = "";
  if ($("#camera-dialog").open) $("#camera-dialog").close();
}

// Plays the item and records it. Returns a video file, or null if the capture was stopped.
async function recordClip(item, label) {
  const session = cameraRequest;
  const type = CAPTURE_TYPES.find((t) => MediaRecorder.isTypeSupported(t));
  if (!type) throw new Error("This browser can't record video.");
  cameraStatus(`${label}: starting the scene…`);
  if (!await command("goto", { item_id: item.id })) throw new Error("Could not start the scene. Check the connection and try again.");
  await new Promise((resolve) => setTimeout(resolve, CAPTURE_START_DELAY_MS));
  if (session !== cameraRequest || camera.cancelled || camera.bulk?.stopped || !camera.stream) return null;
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
  const timer = setInterval(tick, 250);
  camera.timer = timer;
  await stopped;
  clearInterval(timer);
  if (session !== cameraRequest) return null;
  camera.recorder = null;
  if (camera.cancelled || camera.bulk?.stopped) return null;
  return new File(chunks, `camera.${type.startsWith("video/mp4") ? "mp4" : "webm"}`, { type });
}

async function recordCamera() {
  const draft = camera.draft;
  if (editing !== draft || !camera.stream || draft.revision !== group()?.revision) {
    cameraStatus("Open the item's editor again, then try again.", true);
    return;
  }
  const item = draft.item;
  $("#camera-start").disabled = $("#camera-device").disabled = true;
  try {
    const file = await recordClip(item, "Capture");
    if (!file) return;
    cameraStatus("Analyzing…");
    const { video, ...timeline } = await analyzeClip(file, undefined, item.id);
    if (camera.cancelled || editing !== draft) return;
    stopCamera();
    $("#camera-video").hidden = true;
    showCaptureReview([{ name: item.name, oldColors: [...draft.colors], timeline, video }],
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
  camera.onApply();
}

function bulkGroup(bulk) {
  const g = group();
  if (!bulk || g?.id !== bulk.groupId || g.revision !== bulk.revision) {
    cameraStatus("The playlist changed. Close this dialog and reopen Colors from video.", true);
    return null;
  }
  return g;
}

async function analyzeCapture(bulk, item, file) {
  const result = { id: item.id, name: item.name, oldColors: [...item.colors] };
  bulk.results.push(result);
  try {
    const { video, ...timeline } = file ? await analyzeClip(file, undefined, item.id)
      : await api(`/api/captures/analyze?save=${encodeURIComponent(item.id)}`, {});
    result.timeline = timeline;
    result.video = video;
  } catch (err) {
    result.error = err.message;
  }
}

// Analyze the videos saved by an earlier capture again, without the camera or the lights.
async function reviewSavedCaptures() {
  const bulk = camera.bulk;
  const g = bulkGroup(bulk);
  const picks = bulkPicks();
  if (!bulk || !g || !picks.length) return;
  stopCamera();
  $("#camera-items").disabled = true;
  $("#camera-mode").hidden = $("#camera-start").hidden = true;
  for (const [k, index] of picks.entries()) {
    const item = g.playlist[index];
    if (camera.cancelled || camera.bulk !== bulk) return;
    cameraStatus(`Item ${k + 1} of ${picks.length}: analyzing the saved video of ${item.name}…`);
    await analyzeCapture(bulk, item);
  }
  if (camera.cancelled || camera.bulk !== bulk) return;
  const ready = bulk.results.filter((r) => r.timeline).length;
  showCaptureReview(bulk.results, "Save selected", true);
  cameraStatus(`${ready} of ${bulk.results.length} saved videos ready. Clear any item you want to keep as it is.`,
    !ready);
}

async function runBulkCapture() {
  const bulk = camera.bulk;
  const g = bulkGroup(bulk);
  const picks = bulkPicks();
  if (!bulk || !g || !picks.length || !camera.stream) return;
  const returnTo = g.status !== "idle" ? g.current?.id : null;
  $("#camera-items").disabled = $("#camera-device").disabled = true;
  $("#camera-start").hidden = $("#camera-mode").hidden = true;
  $("#camera-stop").hidden = false;
  $("#camera-stop").disabled = false;
  // One item at a time: record, analyze, and save the clip on the Mac, then let the browser
  // free it before the next item records.
  try {
    for (const [k, index] of picks.entries()) {
      const item = g.playlist[index];
      if (!item || bulk.stopped || camera.cancelled || camera.bulk !== bulk || !bulkGroup(bulk)) break;
      const label = `Item ${k + 1} of ${picks.length}: ${item.name}`;
      const file = await recordClip(item, label);
      if (!file || camera.bulk !== bulk) break;
      cameraStatus(`${label}: analyzing…`);
      await analyzeCapture(bulk, item, file);
    }
  } catch (err) {
    cameraStatus(err.message, true);
  }
  if (camera.cancelled || camera.bulk !== bulk) return;
  $("#camera-stop").disabled = true;
  stopCamera();
  $("#camera-video").hidden = true;
  if (!bulkGroup(bulk)) return;
  if (returnTo) await command("goto", { item_id: returnTo });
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

async function saveBulkReview() {
  const bulk = camera.bulk;
  if (!bulkGroup(bulk)) return;
  const items = [];
  $("#camera-review").querySelectorAll("input:checked").forEach((box) => {
    const result = bulk.results[Number(box.value)];
    items.push({ id: result.id, colors: captureColors(result), timeline: result.timeline });
  });
  if (!items.length) return cameraStatus("Choose at least one scene to save.", true);
  if (busy) {
    cameraStatus("The app is busy with another request. Select Save selected again.", true);
    return;
  }
  $("#camera-start").disabled = true;
  cameraStatus("Saving…");
  const body = { playlist_edit: { op: "update", items }, revision: bulk.revision };
  if (await act(groupPath(), body, { onError: (message) => cameraStatus(`Not saved: ${message}`, true) })) {
    closeCamera();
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

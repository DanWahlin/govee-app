import { labeledSwatches } from "./ui.js";
import { drawOffers, sceneOffers } from "./reuse.js";
import { data, editing, group, shownPlaylist } from "./state.js";
import { analyzeClip } from "./api.js";
import { timelineFollowers } from "./followers.js";
import { openCamera } from "./camera.js";

const seconds = (timeline) => Math.round(timeline.duration_ms / 1000);

async function analyzeMotion(draft, file, buildEditor) {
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
    draft.timeline = draft.uploaded = result;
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

export function buildMotionEditor(editor, draft, buildEditor) {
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
  const offers = sceneOffers(draft.item, "timeline", timeline);
  state.textContent = timeline ? "" : offers.length ? "· Available from another playlist item" : "· None";
  drawOffers(panel.querySelector(".saved-timelines"), draft.analysis ? [] : offers, "Use this timeline",
    (saved, groups) => ({ label: `Timeline in ${groups} · ${seconds(saved)} s`, colors: saved.palette }),
    (saved) => {
      Object.assign(draft, { timeline: saved, position: 0, previewStart: null, motionError: false,
        motionStatus: "Timeline copied. Preview or edit it, then select Save." });
      buildEditor();
      document.querySelector(".motion-editor .act-motion").focus();
    });
  content.hidden = !timeline;
  status.hidden = !draft.motionStatus;
  status.textContent = draft.motionStatus || "";
  status.classList.toggle("error", !!draft.motionError);
  const cameraButton = panel.querySelector(".act-camera");
  // Camera capture plays a saved item of the playlist in use.
  cameraButton.hidden = draft.index === null || !shownPlaylist().active || !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined";
  upload.disabled = cameraButton.disabled = !!draft.analysis;
  upload.addEventListener("click", () => input.click());
  cameraButton.addEventListener("click", () => openCamera(draft, buildEditor));
  const analyzeFile = (file) => analyzeMotion(draft, file, buildEditor);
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
    const length = `· ${seconds(timeline)} s`;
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
  const found = panel.querySelector(".motion-found");
  found.hidden = draft.uploaded !== timeline || String(timeline.palette) === String(draft.colors);
  found.querySelector(".swatches").innerHTML = labeledSwatches(timeline.palette);
  found.querySelector(".act-use-colors").addEventListener("click", () => {
    draft.colors = [...timeline.palette];
    draft.motionStatus = "The scene now uses the clip's colors. Change them if you want, then select Save.";
    buildEditor();
    document.querySelector(".motion-editor .act-motion").focus();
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

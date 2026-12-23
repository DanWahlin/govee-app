export const $ = (sel) => document.querySelector(sel);
const DURATIONS = [30, 60, 120, 300, 600, 900, 1200, 1800, 2700, 3600];

export const editorDialog = $("#editor-dialog");

let feedbackTimer;
export function feedback(message, error = false) {
  const el = editorDialog.open ? $("#editor-feedback") : $("#feedback");
  clearTimeout(feedbackTimer);
  $("#feedback").hidden = true;
  el.textContent = message;
  el.classList.toggle("error", error);
  el.hidden = false;
  feedbackTimer = setTimeout(() => { el.hidden = true; }, error ? 6000 : 2500);
}

export function flashError(message) {
  feedback(message, true);
}

/* ---------- helpers ---------- */
export function fmt(seconds) {
  if (seconds == null) return "—";
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
export const fmtLength = (s) => (s % 3600 === 0 ? `${s / 3600}h` : s % 60 === 0 ? `${s / 60}m` : s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`);
export const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const swatches = (colors) => colors.map((c) => `<span class="swatch" style="background:${c};color:${c}"></span>`).join("");
export const labeledSwatches = (colors) => colors.map((c) =>
  `<span class="swatch" role="img" aria-label="${c}" title="${c}" style="background:${c}"></span>`).join("");
export const sceneKey = (s) => `${s.kind}:${JSON.stringify(s.value)}`;

export function showNotice(text, isError) {
  const el = $("#notice");
  el.hidden = !text;
  if (el.textContent !== text) el.textContent = text;
  el.classList.toggle("error", !!isError);
}

export function sceneOptions(scenes, prefix, existing = new Set()) {
  const diy = [], builtIn = [];
  scenes.forEach((scene, i) => {
    const suffix = existing.has(sceneKey(scene)) ? " (Already in playlist)" : "";
    const options = scene.kind === "diy" ? diy : builtIn;
    options.push(`<option value="${prefix}${i}">${escapeHtml(scene.name)}${suffix}</option>`);
  });
  return (diy.length ? `<optgroup label="My DIY scenes">${diy.join("")}</optgroup>` : "") +
    (builtIn.length ? `<optgroup label="Govee scenes">${builtIn.join("")}</optgroup>` : "");
}

// Options for a scene length select. Keeps a saved length that isn't in the list.
export const lengthOptions = (selected) => [...new Set([...DURATIONS, selected].filter(Boolean))]
  .sort((a, b) => a - b).map((s) => `<option value="${s}">${fmtLength(s)}</option>`).join("");

export function togglePanel(button, open) {
  const panel = document.getElementById(button.getAttribute("aria-controls"));
  panel.hidden = !open;
  button.setAttribute("aria-expanded", String(open));
}

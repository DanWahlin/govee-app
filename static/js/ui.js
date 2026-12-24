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
export const fmtLength = (s) => [[Math.floor(s / 3600), "hr"], [Math.floor(s / 60) % 60, "min"], [s % 60, "sec"]]
  .filter(([n]) => n).map(([n, unit]) => `${n} ${unit}`).join(" ");
export const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const swatches = (colors) => colors.map((c) => `<span class="swatch" style="background:${c};color:${c}"></span>`).join("");
// One soft-edged band for each color.
export function paletteGradient(colors) {
  const width = 100 / colors.length;
  const stops = colors.map((c, i) => `${c} ${i ? i * width + 4 : 0}% ${i < colors.length - 1 ? (i + 1) * width - 4 : 100}%`);
  return `linear-gradient(125deg in oklab, ${stops.join(", ")})`;
}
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

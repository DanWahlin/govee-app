import { escapeHtml } from "./ui.js";

export function drawColorChips(container, colors, redraw, onChange, showHex = false) {
  container.replaceChildren();
  colors.forEach((color, k) => {
    const chip = document.createElement("span");
    chip.className = showHex ? "color-chip" : "picked-chip";
    chip.innerHTML = `<input type="color" value="${color}" aria-label="Color ${k + 1}">
      ${showHex ? `<code>${color}</code>` : ""}
      <button type="button" title="Remove color" aria-label="Remove color ${k + 1}">×</button>`;
    const input = chip.querySelector("input");
    input.addEventListener("input", () => {
      colors[k] = input.value.toUpperCase();
      if (showHex) chip.querySelector("code").textContent = colors[k];
      onChange?.();
    });
    const remove = chip.querySelector("button");
    if (!showHex) remove.className = "picked-remove";
    remove.disabled = showHex && colors.length === 1;
    remove.addEventListener("click", () => {
      colors.splice(k, 1);
      redraw();
      container.children[Math.min(k, colors.length - 1)]?.querySelector("input").focus();
    });
    container.append(chip);
  });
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

export function colorPicker(src, colors, onChange) {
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
    drawColorChips(list, colors, changed, onChange);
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
export function extractColors(img) {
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

export function loadImage(file) {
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

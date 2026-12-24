import { $, escapeHtml, sceneKey } from "./ui.js";
import { data, receivedAt } from "./state.js";

const ICICLE_LEDS_PER_STRAND = [3, 5, 7, 5, 3];
const ICICLE_PREVIEW_STRANDS = 10;
const previews = new WeakMap();
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

export function renderLights(g) {
  const active = g.status !== "idle";
  const colors = active && g.current ? g.current.colors : null;
  $("#preview-note").textContent = data.simulated ? "No commands go to real lights." :
    "The preview shows app commands, not live readings.";
  if (g.followers.some((f) => f.icicles)) $("#preview-note").textContent += " Each icicle strand shows one segment.";
  $("#leader-name").textContent = g.leader.name;
  const on = g.leader.power === 1 || active;
  $("#leader-state").innerHTML = `<i class="dot ${on ? "on" : ""}"></i>${g.leader.online === false ? "Offline" : on ? "On" : "Off"}`;
  $("#leader-scene").textContent = colors ? `Plays ${g.current.name}` : "No scene playing";

  const wrap = $("#followers");
  const { followers } = g;
  // Only what the markup uses: a rebuild removes the focused group default.
  const key = JSON.stringify(followers.map((f) => [f.id, f.name, f.segments, f.icicles]));
  if (wrap.dataset.key !== key) {
    wrap.dataset.key = key;
    wrap.innerHTML = followers.map((f) => {
      const body = f.icicles ? renderIcicles(f.segments || ICICLE_PREVIEW_STRANDS)
        : f.segments
          ? `<div class="strip">${renderParts("seg", f.segments)}</div>`
          : `<div class="solid"></div>`;
      return `<div class="light follower">
        <span class="light-name">${escapeHtml(f.name)}</span>
        <div class="visual" aria-hidden="true">${body}</div>
        <p class="live muted small"></p>
        <div class="follower-default"></div>
      </div>`;
    }).join("") || `<p class="muted small empty-list">Use <b>Group options → Edit group</b> to add follower lights.</p>`;
  }
  [...wrap.querySelectorAll(".follower")].forEach((el, i) => {
    const f = followers[i];
    const ownScene = active && g.current?.follower_scenes?.[f.id];
    const liveEffect = active && !ownScene && g.effects?.targets[f.id];
    const failed = g.effects?.failed.includes(f.id);
    const lan = g.animation?.targets.includes(f.id);
    const sent = g.animation?.sent[f.id];
    const followerColors = ownScene ? null : liveEffect ? colors :
      lan ? (sent ? [sent] : null) : colors && (f.segments ? colors : [colors[0]]);
    const defaultScene = g.follower_defaults?.follower_scenes?.[f.id];
    const defaultEffect = g.follower_defaults?.follower_effects?.[f.id];
    const missing = active && g.lan_missing.includes(f.id);
    const live = el.querySelector(".live");
    live.textContent = !active ? ""
      : ownScene ? (defaultScene && sceneKey(defaultScene) === sceneKey(ownScene) ? "" : `This scene uses ${ownScene.name}`)
      : liveEffect ? (failed ? "LAN effect failed" : liveEffect === defaultEffect ? "" : `This scene uses ${data.follower_effects[liveEffect]}`)
      : lan ? (g.animation.failed.includes(f.id) ? "LAN update failed" : "This scene uses its recorded colors")
      : missing ? "Not found on the LAN. Uses fixed colors."
      : (defaultScene || defaultEffect) && !g.current?.follower_effects?.[f.id] ? "This scene uses fixed colors" : "";
    live.hidden = !live.textContent;
    live.classList.toggle("error", failed || missing || !!g.animation?.failed.includes(f.id));
    const visual = el.querySelector(".visual");
    if (liveEffect && !failed) visual.dataset.previewEffect = liveEffect;
    else delete visual.dataset.previewEffect;
    visual.classList.toggle("own-scene", !!ownScene);
    visual.title = ownScene ? "This light plays its own Govee animation. The app can't show its frames."
      : followerColors ? `Preview colors: ${followerColors.join(", ")}` : "";
    const meta = data.effect_metadata?.[liveEffect];
    if (meta && followerColors && !failed) {
      previews.set(visual, { effect: liveEffect, colors: followerColors, meta,
        reversed: f.reversed, started: receivedAt - g.effects.elapsed * 1000 });
      updatePreview(visual);
    } else {
      previews.delete(visual);
      paintFollowerColors(visual, followerColors);
    }
  });
}

function paintFollowerColors(visual, colors, offset = 0, reversed = false) {
  const parts = [...visual.querySelectorAll(".icicle, .seg, .solid")];
  if (reversed) parts.reverse();
  parts.forEach((part, k) => {
    const c = colors ? colors[(k + offset) % colors.length] : "";
    part.style.setProperty("--light-color", c);
    part.classList.toggle("lit", !!c && c !== "#000000");
  });
}

export function updatePreview(visual) {
  const preview = previews.get(visual);
  if (!preview) return;
  const { effect, colors, meta, started, reversed } = preview;
  const position = Math.max(0, performance.now() - started) / (meta.seconds * 1000);
  const step = Math.floor(position);
  if (reducedMotion.matches || effect === "mix" || effect === "blocks-mix") {
    const offset = reducedMotion.matches ? 0 : step;
    if (preview.offset !== offset) paintFollowerColors(visual, colors, offset, reversed);
    preview.offset = offset;
    return;
  }
  const count = visual.querySelectorAll(".icicle, .seg, .solid").length;
  const phase = position - step;
  const frame = Array.from({ length: count }, (_, i) => {
    if (effect === "fade") {
      const level = (1 - Math.cos(2 * Math.PI * phase)) / 2;
      return `color-mix(in srgb, ${colors[i % colors.length]} ${level * 100}%, black)`;
    }
    if (effect === "blocks-left" || effect === "blocks-right") {
      const block = effect === "blocks-left" ? count - 1 - i : i;
      const pass = Math.floor(step / count);
      if ((block - step % count + count) % count < meta.band) return colors[pass % colors.length];
      return colors.length > 1 ? colors[(pass + 1) % colors.length] : "#000000";
    }
    const segment = effect === "sweep-up" ? count - 1 - i : i;
    const head = phase * (count + meta.band);
    return head - meta.band <= segment && segment < head ? colors[step % colors.length] : "#000000";
  });
  paintFollowerColors(visual, frame, 0, reversed);
}

function renderIcicles(strands) {
  const drops = Array.from({ length: strands }, (_, i) =>
    `<span class="icicle">${renderParts("icicle-led", ICICLE_LEDS_PER_STRAND[i % ICICLE_LEDS_PER_STRAND.length])}</span>`);
  return `<div class="icicles" style="--strands:${strands}">${drops.join("")}</div>`;
}

function renderParts(className, count) {
  return `<span class="${className}"></span>`.repeat(count);
}

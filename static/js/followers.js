import { $, feedback, escapeHtml, sceneKey, sceneOptions } from "./ui.js";
import { data, selectedId, group } from "./state.js";
import { updateGroup, scenesFor } from "./api.js";

async function saveSetting(changes) {
  const id = selectedId;
  const result = await updateGroup(changes);
  if (id !== selectedId) return;
  if (result) {
    feedback("Group settings saved.");
  } else {
    $("#duration").value = String(group().step_seconds);
    $("#follow").checked = group().follow_schedule;
    $("#shuffle").checked = group().shuffle;
    renderFollowerDefaults(group(), true);
  }
}

/* ---------- follower scenes ---------- */
const FIXED_FOLLOWER_HELP = "Uses the playlist item's colors instead of a follower scene or effect.";

function followerEffectHelp(effect) {
  return `${data.effect_metadata?.[effect]?.description || data.follower_effects[effect]} Requires LAN Control.`;
}

function followerSceneHelp(kind) {
  return kind === "diy" ? "Plays this light's DIY scene." : "Plays this light's Govee scene.";
}

function setFollowerHelp(select, text) {
  const help = select.parentElement.nextElementSibling;
  if (help.textContent !== text) help.textContent = text;
}

export function updateFollowerDefault(select, defaults) {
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
function followerSelect(f, choices, onChange, labelText = f.name) {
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
  label.append(Object.assign(document.createElement("span"), { textContent: labelText }), select);
  row.append(label, help);
  scenesFor(f.id).then((scenes) => {
    const own = Object.entries(data.follower_effects || {}).filter(([key]) => f.effects?.includes(key));
    select.innerHTML = (isItem ? '<option value="">Group default</option><option value="fixed">Fixed colors</option>'
      : '<option value="">Fixed colors</option>') +
      (own.length ? `<optgroup label="LAN effects">${own.map(([key, name]) => `<option value="effect:${key}">${escapeHtml(name)}</option>`).join("")}</optgroup>` : "") +
      sceneOptions(scenes, "scene:");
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

// Fills the slots that renderLights() makes for each follower.
export function renderFollowerDefaults(g, reset = false) {
  const defaults = g.follower_defaults || {};
  const slots = document.querySelectorAll("#followers .follower-default");
  g.followers.forEach((f, i) => {
    const slot = slots[i];
    const key = JSON.stringify([g.id, f, defaults.follower_scenes?.[f.id], defaults.follower_effects?.[f.id]]);
    if (!reset && slot.dataset.key === key) return;
    const focused = slot.contains(document.activeElement);
    slot.dataset.key = key;
    const row = followerSelect(f, defaults, (value, scenes) => {
      const saved = group().follower_defaults;
      const choices = { follower_scenes: { ...saved?.follower_scenes }, follower_effects: { ...saved?.follower_effects } };
      setFollowerChoice(choices, f.id, value, scenes);
      saveSetting(choices);
    }, "Group default");
    const select = row.querySelector("select");
    select.setAttribute("aria-label", `Default for ${f.name}`);
    slot.replaceChildren(row);
    // The select is disabled until its scenes load.
    if (focused) scenesFor(f.id).then(() => select.focus({ preventScroll: true })).catch(() => {});
  });
}

export function buildFollowerScenes(editor, g, draft) {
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

export function timelineFollowers(g, draft) {
  return g.followers.filter((f) => {
    if (draft.followerFixed?.includes(f.id)) return true;
    if (draft.followerScenes[f.id] || draft.followerEffects[f.id]) return false;
    return f.allows_timeline;
  });
}

$("#duration").addEventListener("change", (e) => saveSetting({ step_seconds: Number(e.target.value) }));
$("#follow").addEventListener("change", (e) => saveSetting({ follow_schedule: e.target.checked }));
$("#shuffle").addEventListener("change", (e) => saveSetting({ shuffle: e.target.checked }));

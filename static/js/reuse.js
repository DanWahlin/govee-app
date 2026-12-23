import { escapeHtml, labeledSwatches, sceneKey } from "./ui.js";
import { data } from "./state.js";

// The different values of `field` that this scene has in all playlists, without the current value.
export function sceneOffers(item, field, current) {
  const found = new Map();
  for (const g of data.groups) {
    for (const other of g.playlist) {
      if (!other[field] || other.id === item.id || sceneKey(other) !== sceneKey(item)) continue;
      const key = JSON.stringify(other[field]);
      if (!found.has(key)) found.set(key, { value: other[field], groups: new Set() });
      found.get(key).groups.add(g.name);
    }
  }
  found.delete(JSON.stringify(current));
  return [...found.values()].map(({ value, groups }) => ({ value, groups: [...groups].join(", ") }));
}

// `describe` gives the label and the colors of a value. `use` gets a copy of the selected value.
export function drawOffers(container, offers, action, describe, use) {
  container.replaceChildren(...offers.map(({ value, groups }) => {
    const { label, colors } = describe(value, groups);
    const row = document.createElement("div");
    row.className = "color-offer";
    row.innerHTML = `<span>${escapeHtml(label)}</span><span class="swatches">${labeledSwatches(colors)}</span>
      <button type="button" class="btn btn-small" aria-label="${escapeHtml(`${action} from ${groups}`)}">${action}</button>`;
    row.querySelector("button").addEventListener("click", () => use(structuredClone(value)));
    return row;
  }));
}

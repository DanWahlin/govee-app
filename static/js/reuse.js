import { escapeHtml, labeledSwatches, sceneKey, swatches } from "./ui.js";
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

// The groups that have playlist items other than `item`.
export const colorSources = (item) => data.groups
  .map((g) => ({ name: g.name, items: g.playlist.filter((other) => other.id !== item.id && other.colors.length) }))
  .filter((g) => g.items.length);

export function drawColorSources(container, item, use) {
  container.replaceChildren(...colorSources(item).flatMap((g) => {
    const heading = document.createElement("h4");
    heading.textContent = g.name;
    return [heading, ...g.items.map((other) => {
      const button = document.createElement("button");
      button.type = "button";
      button.setAttribute("aria-label", `Copy colors from ${other.name} in ${g.name}`);
      button.innerHTML = `<span>${escapeHtml(other.name)}</span><span class="swatches">${swatches(other.colors)}</span>`;
      button.addEventListener("click", () => use([...other.colors]));
      return button;
    })];
  }));
}

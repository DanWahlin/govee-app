import { $ } from "./ui.js";
import { api } from "./api.js";

const dialog = $("#diy-gif-dialog");
const status = $("#diy-gif-status");
const result = $("#diy-gif-result");
const preview = $("#diy-gif-preview");
const download = $("#diy-gif-download");
const generate = $("#btn-generate-gif");
const reference = $("#diy-gif-reference");
const removeReference = $("#btn-remove-gif-reference");
const maxReferenceBytes = 2 * 1024 * 1024;
let gifUrl;

reference.onchange = () => { removeReference.hidden = !reference.files.length; };
removeReference.onclick = () => {
  reference.value = "";
  reference.focus();
  removeReference.hidden = true;
};

function readReference(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(new Error("Could not read the reference GIF."));
    reader.readAsDataURL(file);
  });
}

$("#btn-diy-gif").onclick = () => {
  dialog.showModal();
  if (gifUrl) preview.src = gifUrl;
};
$("#btn-close-gif").onclick = () => dialog.close();
dialog.addEventListener("close", () => preview.removeAttribute("src"));

const settings = $("#gif-settings-dialog");
const settingsStatus = $("#gif-settings-status");
const saveSettings = $("#btn-save-gif-settings");
const endpoint = $("#gif-endpoint");
const model = $("#gif-model");
const keyHeader = $("#gif-key-header");
const key = $("#gif-key");
const keyField = $("#gif-key-field");
const savedKey = $("#gif-saved-key");
const replaceKey = $("#btn-replace-gif-key");
const settingsPath = "/api/diy-gif/settings";
let savedProvider;
let replacingKey = false;

function showKeyState() {
  const canKeep = savedProvider?.has_key
    && endpoint.value.trim() === savedProvider.endpoint.trim()
    && keyHeader.value === savedProvider.auth_header;
  const needsKey = !canKeep || replacingKey;
  savedKey.hidden = !canKeep;
  keyField.hidden = !needsKey;
  key.disabled = keyField.hidden;
  key.required = needsKey;
  if (!needsKey) key.value = "";
  replaceKey.textContent = replacingKey ? "Keep current key" : "Replace key";
  replaceKey.setAttribute("aria-expanded", String(!keyField.hidden));
}

$("#btn-gif-settings").onclick = async () => {
  settings.showModal();
  saveSettings.disabled = true;
  savedProvider = undefined;
  replacingKey = false;
  showKeyState();
  settingsStatus.textContent = "Loading provider settings…";
  try {
    savedProvider = await api(settingsPath);
    endpoint.value = savedProvider.endpoint;
    model.value = savedProvider.model;
    keyHeader.value = savedProvider.auth_header;
    showKeyState();
    settingsStatus.textContent = "";
  } catch (error) {
    settingsStatus.textContent = error.message;
  } finally {
    saveSettings.disabled = false;
  }
};
endpoint.addEventListener("input", showKeyState);
keyHeader.addEventListener("change", showKeyState);
replaceKey.onclick = () => {
  replacingKey = !replacingKey;
  showKeyState();
  if (replacingKey) key.focus();
};
$("#btn-close-gif-settings").onclick = () => settings.close();
settings.addEventListener("close", () => { key.value = ""; });
settings.querySelector("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  saveSettings.disabled = true;
  settingsStatus.textContent = "Saving provider settings…";
  try {
    savedProvider = await api(settingsPath, {
      endpoint: endpoint.value, model: model.value, auth_header: keyHeader.value, key: key.value,
    });
    key.value = "";
    replacingKey = false;
    showKeyState();
    settingsStatus.textContent = "Provider settings saved.";
  } catch (error) {
    settingsStatus.textContent = error.message;
  } finally {
    saveSettings.disabled = false;
  }
});

dialog.querySelector("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const prompt = $("#diy-gif-prompt").value.trim();
  const seconds = Number($("#diy-gif-seconds").value);
  const file = reference.files[0];
  if (!prompt) {
    status.textContent = "Enter an animation prompt.";
    return;
  }
  if (file && file.size > maxReferenceBytes) {
    status.textContent = "Choose a reference GIF up to 2 MiB.";
    return;
  }
  generate.disabled = true;
  status.textContent = "Generating your GIF…";
  try {
    const encoded = file ? await readReference(file) : undefined;
    const response = await fetch("/api/diy-gif", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt, seconds, reference: encoded }),
      signal: AbortSignal.timeout(60000),
    });
    const contentType = response.headers.get("Content-Type");
    if (!response.ok || contentType !== "image/gif") {
      const error = contentType?.startsWith("application/json") ? (await response.json()).error : null;
      throw new Error(error || `The server did not return a GIF (${response.status}).`);
    }
    const nextUrl = URL.createObjectURL(await response.blob());
    if (gifUrl) URL.revokeObjectURL(gifUrl);
    gifUrl = nextUrl;
    if (dialog.open) preview.src = gifUrl;
    download.href = gifUrl;
    $("#diy-gif-timing").textContent = `40 × 12 pixels · 5 frames per second · ${seconds}-second loop`;
    result.hidden = false;
    status.textContent = "GIF ready.";
  } catch (error) {
    status.textContent = error.name === "TimeoutError" ? "The GIF request timed out." : error.message;
    if (gifUrl) status.textContent += " The previous GIF is still available.";
  } finally {
    generate.disabled = false;
  }
});

import { $, feedback, escapeHtml } from "./ui.js";
import { data, group } from "./state.js";
import { act } from "./api.js";

const dialog = $("#lights-dialog");
const signInForm = $("#govee-sign-in");
let testing = null; // device id
let sending = null; // the test request that is not complete

function message(text, error = false) {
  const el = $("#lights-message");
  el.hidden = !text;
  el.textContent = text;
  el.classList.toggle("error", error);
}
const showError = (text) => message(text, true);

function sourceText({ signed_in, updated, error }) {
  if (error) return `${error} The app uses the last saved values.`;
  if (updated) return `From your Govee account, ${new Date(updated * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}. ` +
    (signed_in ? "If you cut, extend, or add a light, select Update from Govee." : "Sign in to update them.");
  if (signed_in) return "Select Update from Govee to read the exact values.";
  return "These values come from Govee's public API, which can be incorrect. For exact values, sign in to Govee.";
}

const segmentLights = (g) => g.followers.filter((f) => f.segments)
  .map((f) => data.devices.find((d) => d.id === f.id)).filter(Boolean);

export function renderLightDetails(g) {
  const lights = segmentLights(g);
  $("#btn-lights").hidden = !lights.length;
  if (!dialog.open) return;
  if (!lights.length) return dialog.close();
  const { signed_in, error } = data.light_details;
  $("#lights-source").textContent = sourceText(data.light_details);
  $("#btn-govee-sign-in").hidden = !signInForm.hidden || (signed_in && !error);
  $("#btn-govee-sign-out").hidden = $("#btn-lights-update").hidden = !signed_in;
  const list = $("#lights-list");
  const key = JSON.stringify([g.id, lights]);
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  // Keep the rows that did not change, because they can have edits that are not saved.
  list.replaceChildren(...lights.map((d) => {
    const rowKey = JSON.stringify(d);
    return [...list.children].find((row) => row.dataset.key === rowKey) || lightRow(d, rowKey);
  }));
}

function lightRow(d, key) {
  const row = document.createElement("fieldset");
  row.className = "light-row";
  row.dataset.key = key;
  row.dataset.device = d.id;
  row.innerHTML = `<legend class="label">${escapeHtml(d.name)}</legend>
    <div class="light-fields">
      <label>Segments <input type="number" class="input light-segments" inputmode="numeric" min="2" max="56" step="1" value="${d.segments}"></label>
      <label class="light-reverse"><input type="checkbox" class="switch" ${d.reversed ? "checked" : ""}> Reverse direction</label>
    </div>
    <p class="muted small">${d.segments === d.auto_segments ? "Automatic value" : `Your value. Govee gives ${d.auto_segments}.`}</p>
    <div class="light-actions">
      <button type="button" class="btn btn-small light-test">Test this light</button>
      <button type="button" class="btn btn-small light-save">Save</button>
    </div>`;
  const count = row.querySelector(".light-segments");
  const body = () => ({ device: d.id, segments: count.valueAsNumber, reversed: row.querySelector(".switch").checked });

  const sendTest = async () => {
    // The text stays the same during a test, so that the controls don't move below the pointer.
    if (testing !== d.id) message("Looking for the light…");
    let sent, result;
    do {
      sent = JSON.stringify(body());
      result = await act("/api/lights/test", JSON.parse(sent), { onError: showError });
    } while (result && count.checkValidity() && sent !== JSON.stringify(body()));
    if (!result) return;
    if (!dialog.open) return finishTest();
    testing = d.id;
    message("Blue must be at the top or left end, and red at the opposite end. If you can't see red, use a lower number. " +
      "If the light is dark after red, use a higher number. If blue and red are at the wrong ends, reverse the direction. " +
      "Then select Save. The light turns off when you save or close.");
  };
  const test = () => {
    if (!sending && count.reportValidity()) sending = sendTest().finally(() => { sending = null; });
  };
  row.querySelector(".light-test").addEventListener("click", test);
  row.querySelector(".light-fields").addEventListener("change", () => { if (testing === d.id) test(); });
  row.querySelector(".light-save").addEventListener("click", async () => {
    if (!count.reportValidity()) return;
    await sending;
    if (!await act("/api/lights/save", body(), { onError: showError })) return;
    testing = null;
    message(`Saved ${d.name}. New values start with the next scene.`);
    $(`.light-row[data-device="${CSS.escape(d.id)}"] .light-save`)?.focus();
  });
  return row;
}

$("#btn-lights").addEventListener("click", () => {
  message("");
  $("#lights-list").dataset.key = "";
  $("#lights-list").replaceChildren(); // drop edits that were not saved
  dialog.showModal();
  renderLightDetails(group());
});
$("#btn-lights-close").addEventListener("click", () => dialog.close());
function finishTest() {
  testing = null;
  act("/api/lights/done", {}, { onError: () => feedback("The test light turns off in 5 minutes.", true) });
}
dialog.addEventListener("close", () => {
  showSignIn(false);
  if (testing && !sending) finishTest();
});

function showSignIn(show) {
  signInForm.reset(); // don't keep the password in the page
  signInForm.hidden = !show;
  $("#govee-code-field").hidden = true;
  renderLightDetails(group());
}
$("#govee-http").hidden = window.isSecureContext;
$("#btn-govee-sign-in").addEventListener("click", () => {
  message("");
  showSignIn(true);
  $("#govee-email").focus();
});
signInForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  message("Signing in to Govee…");
  const body = { email: $("#govee-email").value, password: $("#govee-password").value, code: $("#govee-code").value };
  const result = await act("/api/account/sign-in", body, { onError: showError });
  if (!result || !dialog.open) return;
  if (result.code_needed) {
    $("#govee-code-field").hidden = false;
    $("#govee-code").focus();
    return message("Govee sent a code to your email. Enter it, then select Sign in again.");
  }
  showSignIn(false);
  message("Signed in to Govee.");
  $("#btn-lights-update").focus();
});
$("#btn-govee-sign-out").addEventListener("click", async () => {
  if (await act("/api/account/sign-out", {}, { onError: showError })) message("Signed out. The app keeps the last saved values.");
});
$("#btn-lights-update").addEventListener("click", async () => {
  message("Reading the light details…");
  if (await act("/api/devices/refresh", {}, { onError: showError })) message("");
});

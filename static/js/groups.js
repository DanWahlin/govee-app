import { $, feedback, escapeHtml } from "./ui.js";
import { data, selectedId, editing, group, playlistsOf } from "./state.js";
import { act } from "./api.js";
import { canDiscardEdits, closeEditor } from "./scene-editor.js";

let dialogGroupId = null; // null = creating
let dialogRevision = null;

/* ---------- group dialog ---------- */
function openGroupDialog(groupId) {
  $(".group-options").open = false;
  if (!canDiscardEdits()) return;
  if (editing) closeEditor();
  if (group()) $(".group-options summary").focus({ preventScroll: true });
  dialogGroupId = groupId;
  const g = groupId ? data.groups.find((x) => x.id === groupId) : null;
  dialogRevision = g?.revision;
  $("#dialog-title").textContent = g ? `Edit ${g.name}` : "New group";
  $("#btn-save-group").textContent = g ? "Save" : "Create group";
  $("#btn-delete-group").hidden = !g;
  $("#dialog-error").hidden = true;
  $("#group-name").value = g ? g.name : "";

  const available = (d) => !d.group || d.group === groupId;
  const leaders = data.devices.filter((d) => d.can_lead);
  const leaderSel = $("#group-leader");
  leaderSel.innerHTML = `<option value="">Pick a light…</option>` + leaders.map((d) =>
    `<option value="${escapeHtml(d.id)}" ${available(d) ? "" : "disabled"}>${escapeHtml(d.name)}${available(d) ? "" : " — in another group"}</option>`).join("");
  leaderSel.value = g ? g.leader.id : "";

  const selected = new Set(g ? g.followers.map((f) => f.id) : []);
  const drawFollowers = () => {
    const leader = leaderSel.value;
    const groupName = (id) => (data.groups.find((x) => x.id === id) || {}).name;
    $("#group-followers").innerHTML = data.devices.filter((d) => d.can_follow && d.id !== leader).map((d) => {
      const ok = available(d);
      const meta = ok ? (d.segments ? `${d.segments} segments` : "Solid color") : `In ${escapeHtml(groupName(d.group) || "another group")}`;
      return `<label class="pick ${ok ? "" : "unavailable"}">
        <input type="checkbox" value="${escapeHtml(d.id)}" ${selected.has(d.id) ? "checked" : ""} ${ok ? "" : "disabled"}>
        <span class="pick-name">${escapeHtml(d.name)}</span>
        <span class="pick-meta">${meta}</span>
      </label>`;
    }).join("");
    $("#group-followers").querySelectorAll("input").forEach((box) =>
      box.addEventListener("change", () => (box.checked ? selected.add(box.value) : selected.delete(box.value))));
  };
  leaderSel.onchange = () => { selected.delete(leaderSel.value); drawFollowers(); };
  drawFollowers();
  $("#group-dialog").showModal();
  $("#group-name").focus();
}

$("#group-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = {
    revision: dialogRevision,
    name: $("#group-name").value.trim(),
    leader: $("#group-leader").value,
    followers: [...$("#group-followers").querySelectorAll("input:checked")].map((b) => b.value),
  };
  const err = (m) => { const el = $("#dialog-error"); el.hidden = false; el.textContent = m; };
  if (!body.name) return err("Give the group a name.");
  if (!body.leader) return err("Pick a lead light.");
  const existing = dialogGroupId && data.groups.find((x) => x.id === dialogGroupId);
  if (existing && existing.leader.id !== body.leader && playlistsOf(existing).some((p) => p.items.length) &&
      !confirm("Changing the lead light removes playlist scenes that the new light doesn't have. Continue?")) return;
  const path = dialogGroupId ? `/api/groups/${encodeURIComponent(dialogGroupId)}` : "/api/groups";
  const result = await act(path, body, { onError: err });
  if (result) {
    $("#group-dialog").close();
    feedback(dialogGroupId ? "Group saved." : "Group created.");
  }
});

$("#btn-delete-group").addEventListener("click", async () => {
  const g = data.groups.find((x) => x.id === dialogGroupId);
  if (!g || !confirm(`Delete the ${g.name} group? Its lights stay as they are now.`)) return;
  const result = await act(`/api/groups/${encodeURIComponent(g.id)}/delete`, { revision: dialogRevision }, {
    onError: (m) => { const el = $("#dialog-error"); el.hidden = false; el.textContent = m; },
  });
  if (result) {
    $("#group-dialog").close();
    feedback("Group deleted.");
  }
});
document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => $("#group-dialog").close()));

$("#btn-new-group").addEventListener("click", () => openGroupDialog(null));
$("#btn-empty-new").addEventListener("click", () => openGroupDialog(null));
$("#btn-edit-group").addEventListener("click", () => openGroupDialog(selectedId));

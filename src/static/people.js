"use strict";
const {maximum, recommended} = Object.fromEntries(["maximum", "recommended"].map(key => [key, Number($("workspace").dataset[key])]));
const TABS = ["faces", "meals", "details"], filtered = () => $("search").value.trim() || $("show").value !== "all";
let shown = 0, request = 0, person = null, tab = "faces", stage = "capturing", pendingFace = null, busy = false;

// -- list
const facesPill = item => el("span", {class: "pill " + (item.status === "closed" ? "" : item.faces >= recommended ? "good" : item.faces ? "wait" : "bad")}, item.status === "closed" ? "Closed" : item.faces ? item.faces + " of " + maximum : "No face");
async function load(more = false) {
  const id = ++request, query = new URLSearchParams({q: $("search").value.trim(), show: $("show").value, offset: more ? shown : 0});
  try {
    const data = await api("/api/people?" + query); if (id !== request) return;
    const rows = data.people.map(item => el("button", {type: "button", class: "pick", "data-id": item.id, "aria-pressed": String(Boolean(person && person.id === item.id)), onclick: () => open(item)}, personLine(item), facesPill(item)));
    if (more) $("people-rows").append(...rows); else $("people-rows").replaceChildren(...rows);
    shown = (more ? shown : 0) + rows.length; $("more").hidden = shown >= data.total;
    $("first").hidden = !(data.total === 0 && !filtered()); $("workspace").hidden = !$("first").hidden;
    text("list-status", data.total ? "Showing " + shown + " of " + data.total : "No one matches.");
  } catch (error) { if (id === request) text("list-status", error.message); }
}
$("search").addEventListener("input", later(() => load())); $("show").addEventListener("change", () => load()); $("more").addEventListener("click", () => load(true));

// -- one person
function open(item, show = "faces") {
  person = item; stage = "capturing"; pendingFace = null; $("nobody").hidden = true; $("person").hidden = false; $("first").hidden = true; $("workspace").hidden = false;
  text("guidance", ""); setQuality(null); $("month").value = thisMonth(); $("pin").value = ""; $("preview").dataset.on = "";
  document.querySelectorAll(".pick").forEach(row => row.setAttribute("aria-pressed", String(row.dataset.id === String(person.id))));
  choose(person.status === "closed" ? "meals" : show); render();
  if (innerWidth < 880) $("panel").scrollIntoView({block: "start"});
}
function choose(name) {
  tab = name;
  for (const key of TABS) { $("tab-" + key).setAttribute("aria-selected", String(key === tab)); $("tab-" + key).tabIndex = key === tab ? 0 : -1; $("view-" + key).hidden = key !== tab; }
  if (tab === "meals") loadMeals(); preview();
}
for (const key of TABS) $("tab-" + key).addEventListener("click", () => choose(key));
document.querySelector(".tabs").addEventListener("keydown", event => { const move = {ArrowRight: 1, ArrowLeft: -1}[event.key]; if (!move) return; const open = TABS.filter(key => !$("tab-" + key).hidden); choose(open[(open.indexOf(tab) + move + open.length) % open.length]); $("tab-" + tab).focus(); });
function render() {
  const closed = person.status === "closed";
  $("person-line").replaceChildren(personLine(person)); $("closed").hidden = !closed; $("tab-faces").hidden = $("pin-form").hidden = $("close-account").hidden = closed; $("reopen").hidden = !closed;
  $("edit-roll").value = person.roll_number || ""; $("edit-name").value = person.name; text("pin-state", person.has_pin ? "A PIN is set." : "No PIN yet.");
  text("faces-count", person.faces + " of " + maximum + " saved. " + (person.faces >= maximum ? "Remove them to start again." : person.faces < recommended ? "Capture at least " + recommended + ", for example with and without glasses." : "That is enough."));
  $("capture").disabled = $("upload").disabled = person.faces >= maximum; $("remove-faces").hidden = !person.faces;
  for (const key of ["capturing", "similar", "saved"]) $(key).hidden = key !== stage;
  if (stage === "saved") { text("saved-pill", "Face " + person.faces + " saved"); text("saved-title", person.name + " is ready"); text("saved-text", person.faces + " of " + maximum + " faces, " + (person.has_pin ? "PIN set" : "no PIN yet")); $("add-face").hidden = person.faces >= maximum; steps(3); }
  if (stage === "similar") steps(1);
  preview();
}
function steps(current) { [...$("steps").children].forEach((item, index) => { item.className = index < current ? "done" : index === current ? "now" : ""; if (index === current) item.setAttribute("aria-current", "step"); else item.removeAttribute("aria-current"); }); }
function setQuality(score, enough = false) { text("quality", "Quality " + number(score, 2)); $("meter").className = "meter" + (enough ? " enough" : ""); $("meter").firstElementChild.style.width = Math.round((score || 0) * 100) + "%"; if (stage === "capturing") steps(score === null ? 0 : enough ? 2 : 1); }
const capturing = () => person && person.status === "active" && tab === "faces" && stage === "capturing";
function preview() {
  const on = Boolean(capturing()); if (String(on) === $("preview").dataset.on) return; $("preview").dataset.on = String(on);
  if (on) { $("preview").hidden = false; $("preview").src = "/stream.mjpg?t=" + Date.now(); } else $("preview").removeAttribute("src");
}
$("preview").addEventListener("error", () => { if ($("preview").dataset.on === "true") $("preview").hidden = true; });
// Shows position and quality while someone stands there. The saved face is always a fresh capture.
(async function watch() {
  if (capturing() && !busy && !document.hidden && person.faces < maximum) {
    const id = person.id;
    try {
      const data = await api("/api/enrollment/quality", {method: "POST"});
      if (capturing() && person.id === id && !busy) { if ($("preview").hidden) { $("preview").dataset.on = ""; preview(); } setQuality(data.score, data.ready); text("guidance", data.ready ? "Ready. Hold still." : data.guidance[0]); }
    } catch (error) { if (capturing() && person.id === id && !busy) { setQuality(null); text("guidance", error.message + " You can still upload a photo."); } }
  }
  setTimeout(watch, 1500);
})();
// Runs one change at a time for the chosen person.
async function change(working, path, options, done) {
  if (busy || !person) return null;
  busy = true; say(working); const id = person.id;
  try {
    const data = await api("/api/people/" + id + path, options); load();
    if (!person || person.id !== id) return null;
    if (data.person) person = data.person;
    if (done) done(data); render(); return data;
  } catch (error) {
    if (person && person.id === id && error.data && error.data.confirm) { compare(error.data); say(""); } else say(error.message);
    return null;
  } finally { busy = false; }
}
function compare(question) {
  pendingFace = question.confirm; stage = "similar"; text("similar-text", question.message);
  const other = question.similar;
  $("this-face").replaceChildren(el("img", {class: "photo", src: question.capture, alt: "This capture"}), el("figcaption", {}, "This capture"));
  $("other-face").replaceChildren(other.has_photo ? el("img", {class: "photo", src: personPhoto(other), alt: "Enrolled photo of " + other.name}) : el("div", {class: "photo"}, "No enrolled photo"), el("figcaption", {}, other.name + ", " + (other.roll_number || "no roll number")));
  render(); $("confirm-no").focus();
}
const saved = data => { stage = data.faces >= recommended ? "saved" : "capturing"; pendingFace = null; say("Face " + data.faces + " saved, quality " + number(data.quality, 2) + "."); };
$("capture").addEventListener("click", () => change("Capturing. Hold still…", "/faces", {method: "POST", json: {}}, saved));
$("upload").addEventListener("click", () => $("upload-file").click());
$("upload-file").addEventListener("change", () => { const file = $("upload-file").files[0]; if (!file) return; const form = new FormData(); form.append("photo", file); $("upload-file").value = ""; change("Checking the photo…", "/faces", {method: "POST", body: form}, saved); });
$("confirm-yes").addEventListener("click", () => { const confirm = pendingFace; stage = "capturing"; change("Saving…", "/faces", {method: "POST", json: {confirm}}, saved).then(render); });
$("confirm-no").addEventListener("click", () => { stage = "capturing"; pendingFace = null; render(); say("Not saved."); });
$("add-face").addEventListener("click", () => { stage = "capturing"; render(); });
$("remove-faces").addEventListener("click", async () => { if (await ask("Remove all faces and the photo of " + person.name + "?", "Remove faces", true)) change("Removing…", "/faces", {method: "DELETE"}, () => say("Faces removed.")); });
$("details-form").addEventListener("submit", event => { event.preventDefault(); change("Saving…", "", {method: "PATCH", json: {name: $("edit-name").value, roll_number: $("edit-roll").value}}, () => say("Details saved.")); });
$("pin-form").addEventListener("submit", event => { event.preventDefault(); const pin = $("pin").value; $("pin").value = ""; change("Saving…", "/pin", {method: "PUT", json: {pin}}, () => say("PIN saved.")); });
$("close-account").addEventListener("click", async () => { if (await ask("Close the account of " + person.name + "? Their faces, photos and PIN are deleted.", "Close account", true)) change("Closing…", "/close", {method: "POST"}, () => { say("Account closed."); choose("details"); }); });
$("reopen").addEventListener("click", () => change("Reopening…", "/reopen", {method: "POST"}, () => { say("Account reopened. Capture their faces again."); stage = "capturing"; choose("faces"); }));
$("delete").addEventListener("click", async () => {
  if (!await ask("Delete " + person.name + " completely? This cannot be undone.", "Delete person", true)) return;
  if (await change("Deleting…", "", {method: "DELETE"}, () => say("Person deleted."))) { person = null; $("person").hidden = true; $("nobody").hidden = false; preview(); }
});

// -- meals
const thisMonth = () => { const now = new Date(); return now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0"); };
const dayName = day => { const [y, m, d] = day.split("-").map(Number); return new Date(y, m - 1, d).toLocaleDateString([], {weekday: "short", day: "numeric", month: "short"}); };
async function loadMeals() {
  const id = person.id, month = $("month").value; if (!month) return;
  $("meal-file").href = "/api/people/" + id + "/file?from=" + month;
  try {
    const data = await api("/api/people/" + id + "/meals?month=" + month); if (!person || person.id !== id || $("month").value !== month) return;
    text("meal-counts", data.days.length ? "Breakfast " + data.counts.breakfast + ", lunch " + data.counts.lunch + ", dinner " + data.counts.dinner + ", snacks " + data.days.filter(day => day.snacks).length : "No days in this month."); $("meal-file").hidden = !data.days.length;
    $("meal-rows").replaceChildren(...data.days.flatMap(day => {
      const more = day.notes.join("; ");
      return [cells([dayName(day.day), ...MEALS.map(meal => el("span", {class: day[meal] ? "num" : "muted"}, day[meal] || (day.rebate ? "Rebate" : "–"))), el("span", {class: day.snacks ? "num" : "muted"}, day.snacks || "–")]), ...(more ? [el("tr", {}, el("td", {colspan: 5, class: "muted"}, more))] : [])]; }));
    $("rebates").replaceChildren(...data.rebates.map(rebate => el("li", {}, el("span", {}, "Rebate " + dayName(rebate.first_day) + " to " + dayName(rebate.last_day) + ": " + rebate.reason + (rebate.ended_by ? " (ended early)" : "")),
      rebate.last_day >= data.today && button("End now", async () => { if (!await ask("End this rebate? They can eat again from today.", "End rebate")) return; try { await api("/api/rebates/" + rebate.id + "/end", {method: "POST", json: {}}); say("Rebate ended."); loadMeals(); } catch (error) { say(error.message); } }))));
  } catch (error) { if (person && person.id === id) text("meal-counts", error.message); }
}
$("month").addEventListener("change", loadMeals);
for (const kind of ["correct", "rebate"]) $(kind + "-open").addEventListener("click", () => { $(kind + "-form").reset(); text(kind + "-status", ""); $(kind + "-dialog").showModal(); });
async function saveMeal(kind, path, json, done) { await api("/api/people/" + person.id + path, {method: "POST", json}); $(kind + "-dialog").close(); say(done); loadMeals(); }
onSubmit("correct-form", "correct-status", () => saveMeal("correct", "/corrections", {day: $("correct-day").value, meal: $("correct-meal").value, change: $("correct-change").value, reason: $("correct-reason").value}, "Correction saved."));
onSubmit("rebate-form", "rebate-status", () => saveMeal("rebate", "/rebates", {first_day: $("rebate-first").value, last_day: $("rebate-last").value, reason: $("rebate-reason").value}, "Rebate added."));

// -- adding
document.querySelectorAll("[data-add]").forEach(item => item.addEventListener("click", () => { $("add-form").reset(); text("add-status", ""); $("add-dialog").showModal(); }));
onSubmit("add-form", "add-status", async () => { const data = await api("/api/people", {method: "POST", json: {name: $("add-name").value, roll_number: $("add-roll").value}}); $("add-dialog").close(); open(data.person); say("Added. Now capture their face."); load(); });
let importToken = null;
const RESULTS = {new: ["New", "good"], rename: ["Name changes", "wait"], same: ["No change", ""], error: ["Error", "bad"]};
function resetImport() { importToken = null; $("import-save").disabled = true; $("import-table").hidden = true; }
async function sendList(token) { const form = new FormData(); form.append("list", $("list-file").files[0]); if (token) form.append("token", token); return api("/api/people/import", {method: "POST", body: form}); }
document.querySelectorAll("[data-import]").forEach(item => item.addEventListener("click", () => { $("list-file").value = ""; text("import-status", ""); resetImport(); $("import-dialog").showModal(); }));
$("list-file").addEventListener("change", async () => {
  resetImport(); const file = $("list-file").files[0]; if (!file) return;
  text("import-status", "Checking the list…");
  try {
    const {rows, counts, token} = await sendList(); if ($("list-file").files[0] !== file) return;
    const order = {error: 0, rename: 1, new: 2, same: 3}, visible = [...rows].sort((a, b) => order[a.result] - order[b.result]).slice(0, 200);
    $("import-rows").replaceChildren(...visible.map(row => cells([String(row.line), row.roll_number, row.name, el("span", {}, el("span", {class: "pill " + RESULTS[row.result][1]}, RESULTS[row.result][0]), row.message ? " " + row.message : "")])));
    $("import-table").hidden = false;
    text("import-status", counts.new + " new, " + counts.rename + " name changes, " + counts.same + " unchanged, " + counts.error + (counts.error === 1 ? " error." : " errors.") + (counts.error ? " Fix your file and choose it again." : "") + (rows.length > 200 ? " Showing 200 rows, errors first." : ""));
    if (!counts.error && counts.new + counts.rename) { importToken = token; $("import-save").disabled = false; }
  } catch (error) { text("import-status", error.message); }
});
$("import-save").addEventListener("click", async () => {
  $("import-save").disabled = true; text("import-status", "Saving…");
  try { const {counts} = await sendList(importToken); resetImport(); $("import-dialog").close(); say("Saved " + counts.new + " new people and " + counts.rename + " name changes."); load(); }
  catch (error) { resetImport(); text("import-status", error.message); }
});
load();

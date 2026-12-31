"use strict";
// Shared by every page.
const $ = id => document.getElementById(id);
const text = (id, value) => { if ($(id).textContent !== String(value)) $(id).textContent = value; };
const number = (value, digits = 1) => typeof value === "number" && Number.isFinite(value) ? value.toFixed(digits) : "–";
const money = paise => "₹" + (paise % 100 ? (paise / 100).toFixed(2) : String(paise / 100));
const word = name => name[0].toUpperCase() + name.slice(1);
const MEALS = ["breakfast", "lunch", "dinner"];  // Charged
const SERVINGS = ["breakfast", "lunch", "snacks", "dinner"];
const REASONS = {meal: "Meal counted", repeat: "Already eaten", guest: "Guest coupon", snacks: "Snacks", coupon: "Coupon meal (old rule)", coupon_needed: "Coupon needed (old rule)", rebate: "On rebate", closed: "Account closed",
  not_recognised: "Not recognised", face_mismatch: "Face did not match the roll number", pin_locked: "Too many wrong PINs", not_this_person: "Staff: not this person",
  fault: "Could not be saved", simulation: "Simulated camera", camera_unavailable: "Camera lost", pipeline_failure: "Recognition stopped", identity_matched: "Recognised", identity_not_matched: "Not recognised", simulation_disabled: "Simulated camera"};

async function api(url, options = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 20000);
  const {json, ...rest} = options;
  const headers = {"X-Station": "1", ...(json ? {"Content-Type": "application/json"} : {})};
  try {
    const response = await fetch(url, {...rest, headers, body: json ? JSON.stringify(json) : rest.body, signal: controller.signal, cache: "no-store"});
    if (response.status === 401 && location.pathname !== "/login") { location.assign("/login"); }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw Object.assign(new Error(data.message || "The station could not complete this request."), {data});
    return data;
  } catch (error) {
    if (error.name === "AbortError") throw new Error("The station took too long to respond. Try again.");
    if (error instanceof TypeError) throw new Error("The station is not answering. Check that it is running.");
    throw error;
  } finally { clearTimeout(timer); }
}
// Builds elements from data. Strings always become text, never markup.
function el(tag, options = {}, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(options)) {
    if (key === "onclick") element.addEventListener("click", value);
    else if (key === "class") element.className = value;
    else if (value !== undefined && value !== null && value !== false) element.setAttribute(key, value === true ? "" : value);
  }
  element.append(...children.filter(child => child !== null && child !== undefined && child !== false));
  return element;
}
const button = (label, action, style = "") => el("button", {type: "button", class: style, onclick: action}, label);
const cells = values => el("tr", {}, ...values.map(value => el("td", {}, value)));
const initials = name => name.split(" ").map(part => part[0]).slice(0, 2).join("").toUpperCase();
const personPhoto = person => "/api/people/" + (person.person_id ?? person.id) + "/photo";
const portrait = person => person.has_photo ? el("img", {class: "photo", src: personPhoto(person), alt: "Enrolled photo of " + person.name, loading: "lazy"}) : el("span", {class: "photo", "aria-hidden": "true"}, initials(person.name));
const personLine = person => el("div", {class: "person"}, portrait(person), el("span", {}, el("b", {}, person.name), el("span", {class: "num small muted"}, person.roll_number || "No roll number")));
let toastTimer;
const say = message => { text("toast", message || ""); clearTimeout(toastTimer); if (message) toastTimer = setTimeout(() => text("toast", ""), Math.max(6000, message.length * 90)); };

// A question in the page's own style. Resolves to true or false.
function ask(question, yes, dangerous = false) {
  return new Promise(resolve => {
    const dialog = el("dialog", {"aria-label": question});
    const done = answer => { dialog.close(); dialog.remove(); resolve(answer); };
    dialog.append(el("div", {class: "stack"}, el("p", {}, question), el("div", {class: "row"}, button(yes, () => done(true), dangerous ? "danger" : "main"), button("Cancel", () => done(false)))));
    dialog.addEventListener("cancel", event => { event.preventDefault(); done(false); });
    document.body.append(dialog); dialog.showModal(); dialog.querySelectorAll("button")[1].focus();
  });
}
function showPhoto(url, title) {
  const dialog = el("dialog", {"aria-label": title}, el("div", {class: "stack"}, el("h2", {}, title), el("img", {id: "photo-large", src: url, alt: title}), button("Close", () => dialog.close())));
  dialog.addEventListener("close", () => dialog.remove()); document.body.append(dialog); dialog.showModal();
}
// Runs a form's action once at a time and shows a failure where the person is looking.
function onSubmit(id, status, action) {
  if (!$(id)) return;
  $(id).addEventListener("submit", async event => {
    event.preventDefault(); const submit = $(id).querySelector("[type=submit]"); submit.disabled = true; text(status, "");
    try { await action(); } catch (error) { text(status, error.message); } finally { submit.disabled = false; }
  });
}
function later(action, wait = 300) { let timer; return () => { clearTimeout(timer); timer = setTimeout(action, wait); }; }
document.querySelectorAll("[data-close]").forEach(item => item.addEventListener("click", () => item.closest("dialog").close()));

if ($("sign-out")) {
  $("sign-out").addEventListener("click", async () => { try { await api("/api/logout", {method: "POST"}); } catch {} location.assign("/login"); });
  let cameraOff = false;
  const showState = async () => {
    let label = "Offline", style = "bad", known = false;
    try { const data = await api("/api/door"); known = true; cameraOff = data.camera_off; [label, style] = data.camera ? ["Online", "good"] : [cameraOff ? "Camera off" : "Camera lost", "wait"]; } catch {}
    text("station-state", label); $("station-state").className = "pill " + style;
    $("camera-switch").hidden = !known; text("camera-switch", cameraOff ? "Turn camera on" : "Turn camera off");
  };
  $("camera-switch").addEventListener("click", async () => {
    const on = cameraOff;
    if (!on && !await ask("Turn the camera off? Nobody can check in by face until it is on again. PIN and staff approval still work during meals.", "Turn camera off")) return;
    $("camera-switch").disabled = true; say(on ? "Turning the camera on…" : "Turning the camera off…");
    try { await api("/api/staff/camera", {method: "POST", json: {on}}); say(on ? "The camera is on." : "The camera is off."); }
    catch (error) { say(error.message); }
    await showState(); $("camera-switch").disabled = false;
  });
  (async function watch() { if (!document.hidden) await showState(); setTimeout(watch, 8000); })();
}

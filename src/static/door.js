"use strict";
let lastEvent = null, cameraOn = null, step = null, purpose = null, roll = "", typed = "", touched = 0, sending = false;
const voice = new Voice(window);
// Browsers allow speech only after a touch, so the screen starts with one.
$("start").querySelector("button").addEventListener("click", () => { $("start").hidden = true; voice.turnOn(); document.documentElement.requestFullscreen?.().catch(() => {}); });

function showCamera(on) {
  if (on === cameraOn) return;
  cameraOn = on; $("camera").hidden = !on; $("camera-off").hidden = on;
  if (on) $("camera").src = "/stream.mjpg?t=" + Date.now(); else $("camera").removeAttribute("src");
}
async function poll() {
  try {
    const data = await api("/api/door"), {show, meal, next} = data;
    text("meal", meal ? word(meal.name) + " " + meal.start + "–" + meal.end : "Closed. " + word(next.name) + " at " + next.start);
    text("time", data.clock); $("simulated").hidden = !data.simulated_door; showCamera(data.camera);
    $("result").dataset.tone = show.tone; text("title", show.title); text("message", show.message);
    $("guide").toggleAttribute("hidden", !data.camera || !["empty", "waiting", "type_roll"].includes(show.code));
    $("use-roll").hidden = data.mode !== "roll_face"; $("use-pin").disabled = $("use-roll").disabled = !meal; if (!meal && !$("pad").hidden) closePad(); text("call", data.help ? "Staff called" : "Call staff"); $("call").disabled = data.help;
    if (show.id !== null && show.id !== lastEvent) { lastEvent = show.id; voice.say(show.title + ". " + show.message); }
  } catch {
    $("result").dataset.tone = "wait"; text("title", "Please see staff"); text("message", "The station is not answering"); showCamera(false); $("guide").toggleAttribute("hidden", true);
  }
  if (!$("pad").hidden && Date.now() - touched > 20000) closePad();
  setTimeout(poll, 400);
}
$("call").addEventListener("click", () => api("/api/door/help", {method: "POST"}).catch(error => text("message", error.message)));

// The screen may have no keyboard, so it draws its own.
function draw() { text("typed", step === "pin" ? "●".repeat(typed.length) : typed); touched = Date.now(); }
function press(key) {
  if (sending) return;
  text("pad-status", "");
  typed = key === "⌫" ? typed.slice(0, -1) : key === "Clear" ? "" : (typed + key).slice(0, step === "pin" ? 4 : 32); draw();
  if (step === "pin" && typed.length === 4) send();
}
function askFor(next) {
  step = next; typed = ""; const digits = next === "pin";
  text("pad-title", digits ? "Type your 4-digit PIN" : "Type your roll number"); text("pad-status", "");
  $("pad").className = digits ? "pad" : "pad letters";
  $("keys").replaceChildren(...(digits ? [..."123456789", "Clear", "0", "⌫"] : [..."1234567890QWERTYUIOPASDFGHJKL-ZXCVBNM_.⌫"]).map(key => { const item = button(key, () => press(key)); if (key === "⌫") item.setAttribute("aria-label", "Delete last"); return item; }));
  $("pad-next").hidden = digits; draw();
}
function openPad(why) { purpose = why; askFor("roll"); $("pad").hidden = false; $("keys").firstChild.focus(); }
function closePad() { typed = roll = ""; $("typed").textContent = ""; $("pad").hidden = true; }
async function send() {
  if (sending || !typed) return;
  if (step === "roll" && purpose === "pin") { roll = typed; askFor("pin"); return; }
  sending = true;
  try {
    const value = typed;
    if (step === "pin") { typed = ""; await api("/api/door/pin", {method: "POST", json: {roll_number: roll, pin: value}}); }
    else await api("/api/door/roll", {method: "POST", json: {roll_number: value}});
    closePad();
  } catch (error) { askFor("roll"); text("pad-status", error.message); } finally { sending = false; }
}
$("pad-next").addEventListener("click", send);
$("pad-cancel").addEventListener("click", closePad);
$("use-pin").addEventListener("click", () => openPad("pin"));
$("use-roll").addEventListener("click", () => openPad("face"));
document.addEventListener("keydown", event => {
  if ($("pad").hidden) return;
  if (event.key === "Escape") closePad();
  else if (event.key === "Backspace") press("⌫");
  else if (event.key === "Enter" && !(event.target instanceof HTMLButtonElement)) send();
  else if ((step === "pin" ? /^[0-9]$/ : /^[A-Za-z0-9._-]$/).test(event.key) && !event.ctrlKey) press(event.key.toUpperCase());
});
poll();

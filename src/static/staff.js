"use strict";
let latest = null, drawn = {};
// Redraw a part only when it changed, so focus and photos are not disturbed every second.
function changed(part, value) { const key = JSON.stringify(value); if (drawn[part] === key) return false; drawn[part] = key; return true; }
async function act(url, json, done) {
  try { const data = await api(url, {method: "POST", json: json || {}}); say(done || (data.name ? data.name + ": " : "") + data.message); refresh(); }
  catch (error) { say(error.message); }
}
const box = (url, alt, missing) => url ? el("img", {class: "photo", src: url, alt}) : el("div", {class: "photo"}, missing);
function drawLatest(data) {
  latest = data.latest; if (!changed("latest", [latest, data.meal, data.next])) return;
  $("latest").hidden = !latest; $("nobody").hidden = !!latest; $("result").hidden = !latest;
  if (!latest) { text("nobody-title", data.meal ? "Nobody yet" : "The mess is closed"); text("nobody-text", (data.meal ? "" : word(data.next.name) + " from " + data.next.start + ". ") + "People appear here as they arrive."); return; }
  text("result", latest.message); $("result").className = "pill " + (latest.opens ? "good" : "bad");
  $("live").replaceChildren(box(latest.has_live && "/api/staff/events/" + latest.id + "/photo", "Face at the door", "No picture"), el("figcaption", {}, "At the door, " + latest.at));
  $("enrolled").replaceChildren(box(latest.has_photo && personPhoto(latest), "Enrolled photo", latest.code === "guest" ? "Guest" : latest.name ? "No enrolled photo" : "Unknown person"), el("figcaption", {}, "Enrolled photo"));
  text("name", latest.name || "Not recognised"); text("roll", latest.roll_number || "");
  $("latest-coupons").hidden = !latest.person_id;
  $("wrong").hidden = $("hint").hidden = !latest.record_id;
}
function drawWaiting(data) {
  if (!changed("waiting", data.help)) return;
  $("waiting").replaceChildren(data.help ? el("li", {}, el("b", {}, "Someone called staff at the door"), button("Done", () => act("/api/staff/dismiss", {}, "Done."), "main")) : el("li", {class: "muted"}, "Nobody is waiting."));
}
function drawAttempts(items) {
  if (!changed("attempts", items)) return;
  const today = new Date().toDateString();
  $("attempts").replaceChildren(...(items.length ? items.map(item => {
    const time = new Date(item.taken_at), reason = REASONS[item.reason] || item.reason;
    return el("li", {}, el("span", {}, el("span", {class: "num"}, (time.toDateString() === today ? "" : time.toLocaleDateString([], {day: "numeric", month: "short"}) + " ") + time.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", hour12: false})), " " + (item.name ? item.name + ", " + reason.toLowerCase() : reason)),
      item.has_photo && button("See photo", () => showPhoto("/api/attempts/" + item.id + "/photo", item.name || reason)));
  }) : [el("li", {class: "muted"}, "None.")]));
}
async function refresh() {
  try {
    const data = await api("/api/staff"), {counts, active, on_rebate} = data.today;
    const problem = data.clock_problem || (data.camera ? "" : data.camera_off ? "The camera is turned off. PIN and approval still work during meals." : "The camera is not working. It is tried again by itself. PIN and approval still work.") || (data.simulated_door ? "Simulated door: no lock is connected, so nothing opens." : "");
    $("problem").hidden = !problem; text("problem", problem);
    $("guest").disabled = !data.meal || data.meal === "snacks"; drawLatest(data); drawWaiting(data); drawAttempts(data.attempts);
    if (changed("today", data.today)) {
      $("counts").replaceChildren(...[["Breakfast", counts.breakfast], ["Lunch", counts.lunch], ["Snacks", data.today.snacks], ["Dinner", counts.dinner], ["Guests", data.today.guests]].map(([label, count]) => el("div", {}, el("b", {}, String(count)), label)));
      text("people-count", active ? active + (active === 1 ? " person, " : " people, ") + on_rebate + " on rebate" : "No one is enrolled yet.");
    }
  } catch (error) { $("problem").hidden = false; text("problem", error.message + " What you see below may be out of date."); if (!latest) text("nobody-title", "Not connected"); }
}
$("wrong").addEventListener("click", async () => { const {record_id, name} = latest; if (await ask("Cancel this meal for " + name + " and keep the photo as a failed attempt?", "Cancel the meal", true)) act("/api/meals/" + record_id + "/not-this-person", {}, "Meal cancelled."); });
$("guest").addEventListener("click", async () => { if (await ask("Did you take one paper coupon from the guest? This counts one meal and opens the door.", "Coupon received")) act("/api/staff/guest", {}); });
// -- coupons
let payer = null, paying = false;
async function openCoupons(person) {
  payer = {id: person.person_id ?? person.id, name: person.name, roll: person.roll_number}; text("coupon-title", payer.name + (payer.roll ? ", " + payer.roll : "")); text("coupon-status", ""); $("coupon-quantity").value = "1";
  $("coupon-items").replaceChildren(); $("coupon-entries").replaceChildren(); text("coupon-balance", "–"); text("coupon-spent", "–"); $("coupon-dialog").showModal(); await loadCoupons();
}
async function loadCoupons() {
  const id = payer.id;
  try {
    const data = await api("/api/people/" + id + "/coupons"); if (payer.id !== id) return;
    text("coupon-balance", money(data.balance)); text("coupon-spent", money(data.spent));
    const many = Number($("coupon-quantity").value);
    $("coupon-items").replaceChildren(...(data.items.length ? data.items.map(item => { const pay = button(item.name + " " + money(item.price * many), () => couponAction("/api/people/" + id + "/coupons/spend", {item_id: item.id, quantity: many}), "main"); pay.disabled = item.price * many > data.balance; return pay; }) : [el("p", {class: "muted"}, "Nothing is on sale. An admin adds items under Settings.")]));
    $("coupon-entries").replaceChildren(...(data.entries.length ? data.entries.map(entry => el("li", {}, el("span", {}, el("span", {class: "num"}, (entry.amount > 0 ? "+" : "−") + money(Math.abs(entry.amount))), " " + entry.detail + (entry.undone ? " (undone)" : ""), el("br"), el("span", {class: "muted"}, new Date(entry.created_at).toLocaleString([], {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false}) + " by " + entry.username)),
      entry.can_undo && button("Undo", () => couponAction("/api/coupons/" + entry.id + "/undo", {})))) : [el("li", {class: "muted"}, "No coupons yet.")]));
  } catch (error) { text("coupon-status", error.message); }
}
async function couponAction(url, json) {
  if (paying) return; paying = true;
  try { const data = await api(url, {method: "POST", json}); $("coupon-quantity").value = "1"; await loadCoupons(); text("coupon-status", data.message); }
  catch (error) { text("coupon-status", error.message); } finally { paying = false; }
}
$("coupon-quantity").addEventListener("change", loadCoupons);
$("latest-coupons").addEventListener("click", () => openCoupons(latest));
$("coupon-booklet").addEventListener("click", async () => { if (await ask("Did " + payer.name + " pay for a ₹500 booklet?", "Yes, add ₹500")) couponAction("/api/people/" + payer.id + "/coupons/booklet", {}); });
let search = 0;
$("find").addEventListener("input", later(async () => {
  const id = ++search, q = $("find").value.trim(); if (!q) { $("found").replaceChildren(); return; }
  try {
    const data = await api("/api/people?" + new URLSearchParams({q, show: "active"})); if (id !== search) return;
    $("found").replaceChildren(...data.people.slice(0, 8).map(person => el("li", {}, personLine(person), el("span", {class: "row"}, button("Coupons", () => openCoupons(person)), button("Approve", async () => {
      if (await ask("Is " + person.name + " (" + (person.roll_number || "no roll number") + ") standing at the door?", "Yes, approve")) { act("/api/staff/approve", {person_id: person.id}); $("find").value = ""; $("found").replaceChildren(); }
    })))), ...(data.total > 8 ? [el("li", {class: "muted"}, "And " + (data.total - 8) + " more. Type more to narrow it.")] : data.total ? [] : [el("li", {class: "muted"}, "No active person matches.")]));
  } catch (error) { if (id === search) say(error.message); }
}));
(async function loop() { if (!document.hidden) await refresh(); setTimeout(loop, 1500); })();

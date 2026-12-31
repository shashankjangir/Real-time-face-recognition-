"use strict";
// Used by Settings and Reports. Each page has only some of the forms.
const rupees = paise => paise === null ? "–" : (paise / 100).toFixed(2);
async function load(fill = true) {
  const data = await api("/api/settings"), {semester} = data;
  if ($("times-form") && fill) { for (const meal of SERVINGS) { $(meal + "-start").value = data.times[meal][0]; $(meal + "-end").value = data.times[meal][1]; } $("mode").value = data.mode; }
  if ($("rates")) {
    $("rates").replaceChildren(...data.rates.map(rate => cells([rate.valid_from, ...MEALS.map(meal => rupees(rate[meal])), rupees(rate.fixed_monthly), rupees(rate.old_daily)])));
    $("rates-table").hidden = !data.rates.length; $("rates-empty").hidden = Boolean(data.rates.length);
    text("semester", semester.first ? "Records from " + semester.first + " to " + semester.last + ". " + (semester.exported ? "The export is up to date." : "Export before closing.") : "There are no records yet.");
    $("semester-export").hidden = !semester.first; $("close-form").hidden = !semester.exported;
  }
  const problem = data.clock_problem || (semester.due ? "The records are more than 6 months old. Export and close the semester under Reports." : "");
  $("problem").hidden = !problem; text("problem", problem);
}
const save = (form, status, action, done) => onSubmit(form, status, async () => { await action(); say(done); await load(false); });
save("times-form", "times-status", () => api("/api/settings/times", {method: "PUT", json: {times: Object.fromEntries(SERVINGS.map(meal => [meal, [$(meal + "-start").value, $(meal + "-end").value]]))}}), "Meal times saved.");
save("mode-form", "mode-status", () => api("/api/settings/mode", {method: "PUT", json: {mode: $("mode").value}}), "Station mode saved.");
save("rates-form", "rates-status", async () => { await api("/api/settings/rates", {method: "POST", json: {valid_from: $("valid_from").value, ...Object.fromEntries([...MEALS, "fixed_monthly", "old_daily"].map(name => [name, $("rate-" + name).value]))}}); $("rates-form").reset(); }, "Rates added.");
save("close-form", "close-status", async () => { try { await api("/api/semester/close", {method: "POST", json: {confirm: $("close-confirm").value, password: $("close-password").value}}); $("close-form").reset(); } finally { $("close-password").value = ""; } }, "The semester is closed. Import the new list under People.");
if ($("zip-form")) {
  $("zip-form").addEventListener("submit", event => { event.preventDefault(); say("Preparing the files. This can take a minute for many people."); location.assign("/api/reports/month?month=" + $("zip-month").value); });
  $("semester-export").addEventListener("click", () => {
    say("Preparing the export. This can take a minute for many people."); let tries = 0;
    const timer = setInterval(() => { if (++tries > 100) clearInterval(timer); load(false).then(() => { if (!$("close-form").hidden) { clearInterval(timer); say("The export is ready."); } }).catch(() => {}); }, 3000);
  });
}
if ($("become-door")) {
  $("become-door").addEventListener("click", async () => { if (!await ask("Sign out here and show only the door screen in this browser?", "Use as door screen")) return; try { await api("/api/accounts/door-screen", {method: "POST"}); location.assign("/door"); } catch (error) { say(error.message); } });
  const camera = $("health-camera");
  (async function health() {
    if (!document.hidden) try {
      const {telemetry, camera: info, avg_latency_ms} = await api("/api/stats");
      $("health").replaceChildren(...[[number(telemetry.capture_fps), "Pictures per second"], [number(telemetry.recognition_fps), "Checked per second"], [number(avg_latency_ms, 0), "Milliseconds to decide"], [telemetry.counts.dropped + telemetry.counts.stale, "Pictures skipped"]].map(([value, label]) => el("div", {}, el("b", {}, String(value)), label)));
      text("health-note", ({Picamera2Backend: "Pi camera", OpenCVBackend: "USB camera", SyntheticBackend: "Simulated camera: nobody is admitted by face"}[info.backend] || "Camera") + ", " + info.resolution.join(" × ") + (info.autofocus ? ", continuous autofocus" : "") + ". Averages since the station started. Accuracy has not been measured.");
      if (camera.hidden) { camera.hidden = false; camera.src = "/stream.mjpg?t=" + Date.now(); }
    } catch (error) { text("health-note", error.message); $("health").replaceChildren(); camera.hidden = true; camera.removeAttribute("src"); }
    setTimeout(health, 4000);
  })();
}
if ($("item-form")) {
  const loadItems = async () => {
    const {items} = await api("/api/coupon-items");
    $("coupon-items").replaceChildren(...(items.length ? items.map(item => el("li", {}, el("span", {}, el("b", {}, item.name), " " + money(item.price) + " ", el("span", {class: "pill " + (item.active ? "good" : "")}, item.active ? "On sale" : "Off sale")),
      button(item.active ? "Take off sale" : "Put on sale", async () => { try { await api("/api/coupon-items/" + item.id, {method: "PATCH", json: {active: !item.active}}); await loadItems(); } catch (error) { say(error.message); } }))) : [el("li", {class: "muted"}, "No items yet.")]));
  };
  onSubmit("item-form", "item-status", async () => { await api("/api/coupon-items", {method: "POST", json: {name: $("item-name").value, price: $("item-price").value}}); $("item-form").reset(); await loadItems(); say("Item added."); });
  loadItems().catch(error => text("item-status", error.message));
}
load().catch(error => { $("problem").hidden = false; text("problem", error.message); });

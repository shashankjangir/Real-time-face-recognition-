"use strict";
const PAGE = 50, DOOR = {not_configured: "Simulated", succeeded: "Opened", failed: "Failed to open", pending: "Uncertain"};
let shown = 0, request = 0;
async function load(more = false) {
  const id = ++request, query = new URLSearchParams({hours: $("hours").value, limit: PAGE, offset: more ? shown : 0});
  const q = $("q").value.trim(), decision = $("decision").value;
  if (q) query.set("q", q); if (decision) query.set("decision", decision);
  if ($("export")) $("export").href = "/api/csv?hours=" + $("hours").value;
  try {
    const {logs} = await api("/api/logs?" + query); if (id !== request) return;
    const rows = logs.map(log => { const allowed = log.decision === "allow" || (!log.decision && log.status === "verified");
      return cells([el("span", {class: "num small"}, new Date(log.timestamp).toLocaleString([], {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false})),
        el("span", {}, el("b", {}, log.name === "System" ? "Station" : log.name), log.roll_number ? el("span", {class: "num small muted"}, " " + log.roll_number) : ""),
        log.name === "System" ? el("span", {class: "pill wait"}, "Notice") : el("span", {class: "pill " + (allowed ? "good" : "bad")}, allowed ? "Allowed" : "Denied"), REASONS[log.reason] || (log.reason || "").replaceAll("_", " "), DOOR[log.action_outcome] || ""]); });
    if (more) $("rows").append(...rows); else $("rows").replaceChildren(...rows);
    shown = (more ? shown : 0) + rows.length; $("more").hidden = rows.length < PAGE;
    text("summary", shown ? "Showing the newest " + shown + "." : q || decision ? "Nothing matches in this period." : "Nothing happened in this period.");
  } catch (error) { if (id === request) text("summary", error.message); }
}
$("q").addEventListener("input", later(() => load()));
for (const id of ["decision", "hours"]) $(id).addEventListener("change", () => load());
$("more").addEventListener("click", () => load(true));
load();

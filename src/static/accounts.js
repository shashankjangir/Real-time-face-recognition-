"use strict";
// Sign in, change own password, and (for admins) manage accounts. Each page has only some of the forms.
onSubmit("login-form", "form-status", async () => { await api("/api/login", {method: "POST", json: {username: $("username").value, password: $("password").value}}); location.assign("/"); });
onSubmit("own-password-form", "form-status", async () => {
  if ($("new").value !== $("repeat").value) throw new Error("The two new passwords differ.");
  await api("/api/account/password", {method: "POST", json: {current: $("current").value, new: $("new").value}}); location.assign("/login");
});
if ($("account-rows")) {
  let resetting = null;
  const change = async (account, json, done) => { try { await api("/api/accounts/" + account.id, {method: "PATCH", json}); say(done); await load(); } catch (error) { say(error.message); } };
  const load = async () => {
    const {accounts, you} = await api("/api/accounts");
    $("account-rows").replaceChildren(...accounts.map(account => el("li", {}, el("span", {}, el("b", {}, account.username + (account.id === you ? " (you)" : "")), " ", el("span", {class: "pill" + (account.active ? "" : " bad")}, account.active ? word(account.role) : "Disabled")),
      el("span", {class: "row"}, button("Reset password", () => { resetting = account; text("reset-title", "New password for " + account.username); text("reset-status", ""); $("reset-password").value = ""; $("reset-dialog").showModal(); }),
        account.id !== you && (account.active ? button("Disable", async () => { if (await ask("Disable " + account.username + "? They are signed out at once.", "Disable", true)) change(account, {active: false}, account.username + " is disabled."); }, "danger") : button("Enable", () => change(account, {active: true}, account.username + " is enabled.")))))));
  };
  onSubmit("add-account-form", "form-status", async () => { const username = $("username").value.trim(); await api("/api/accounts", {method: "POST", json: {username, role: $("role").value, password: $("password").value}}); $("add-account-form").reset(); await load(); say(username + " can now sign in."); });
  onSubmit("reset-form", "reset-status", async () => { await api("/api/accounts/" + resetting.id, {method: "PATCH", json: {password: $("reset-password").value}}); $("reset-dialog").close(); $("reset-password").value = ""; say("Password changed for " + resetting.username + ". They must sign in again."); });
  load().catch(error => say(error.message));
}

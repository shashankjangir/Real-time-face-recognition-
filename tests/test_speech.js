const assert = require("node:assert/strict");
const fs = require("node:fs"), vm = require("node:vm");
const context = {};
vm.createContext(context);
vm.runInContext(fs.readFileSync("src/static/speech.js", "utf8") + "\nthis.Voice = Voice;", context);
let voices = [{localService: false, lang: "en", name: "online"}, {localService: true, lang: "hi"}, {localService: true, lang: "en-IN"}];
const spoken = [], order = [];
const host = {
  speechSynthesis: {getVoices: () => voices, speak: item => { order.push("speak"); spoken.push(item); }, cancel: () => order.push("cancel")},
  SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } }
};
const voice = new context.Voice(host);
assert.equal(voice.say("Asha. Lunch counted"), false); assert.equal(spoken.length, 0);
assert.equal(voice.turnOn(), true);
assert.equal(voice.say("Asha. Lunch counted"), true);
assert.equal(spoken[0].text, "Asha. Lunch counted"); assert.equal(spoken[0].lang, "en-IN");
assert.deepEqual(order, ["cancel", "speak"]);
voices = [{localService: true, lang: "hi"}]; voice.say("Bala"); assert.equal(spoken[1].lang, "hi");
voices = [{localService: false, lang: "en"}]; assert.equal(voice.say("Private name"), false); assert.equal(spoken.length, 2);
voices = [{localService: true, lang: "en"}]; host.speechSynthesis.speak = () => { throw new Error("audio"); }; assert.equal(voice.say("Asha"), false);
const silent = new context.Voice({}); assert.equal(silent.turnOn(), false); assert.equal(silent.say("Asha"), false);
console.log("Speech tests passed: starts silent, local voices only, newest result first, unsupported and failing browsers.");

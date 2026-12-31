"use strict";
// Speaks results at the door, using only voices installed on the device.
class Voice {
  constructor(host) { this.host = host; this.on = false; }
  turnOn() { this.on = Boolean(this.host.speechSynthesis && this.host.SpeechSynthesisUtterance); return this.on; }
  say(message) {
    if (!this.on) return false;
    const synth = this.host.speechSynthesis;
    const voices = synth.getVoices().filter(voice => voice.localService);
    const voice = voices.find(item => item.lang.startsWith("en")) || voices[0];
    if (!voice) return false;
    // The person in front matters most, so a new result replaces the last one.
    synth.cancel();
    const utterance = new this.host.SpeechSynthesisUtterance(message);
    utterance.voice = voice; utterance.lang = voice.lang;
    try { synth.speak(utterance); return true; } catch { return false; }
  }
}

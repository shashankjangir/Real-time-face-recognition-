"use strict";
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const source = fs.readFileSync(path.join(__dirname,"../src/static/dashboard.js"),"utf8");
const text = new Map();
const context = vm.createContext({text:(id,value)=>text.set(id,value), Date});
vm.runInContext(source.slice(source.indexOf("function renderEvaluation("), source.indexOf("async function updateEvaluation(")),context);
context.renderEvaluation({status:"success",accuracy:0,known_identity_accuracy:0,
  unknown_rejection_rate:0,false_acceptance_rate:1,false_rejection_rate:1,
  correct_captures:0,test_captures:4,invalid_captures:1,threshold:.08,threshold_matches:false,
  scope:"Independent tests",generated_at_utc:"2026-10-24T00:00:00Z"});
assert.equal(text.get("evaluation-accuracy"),"0.0%");
assert.equal(text.get("evaluation-errors"),"100.0% / 100.0%");
assert.match(text.get("evaluation-note"),/threshold differs/);
context.renderEvaluation({status:"unavailable",message:"Run evaluation"});
assert.equal(text.get("evaluation-accuracy"),"Not measured");
assert.equal(text.get("evaluation-errors"),"—");
assert.equal(text.get("evaluation-note"),"Run evaluation");
console.log("Measurement UI tests passed: zero accuracy, error rates, mismatch warning, unavailable state.");

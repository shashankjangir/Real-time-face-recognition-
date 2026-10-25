"use strict";
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const elements = new Map();
function element(id = '') {
  if (!elements.has(id)) elements.set(id, {value:'', children:[], hidden:false, isConnected:true,
    addEventListener(type, fn) { if (type === 'close') this.onClose = fn; else this[type] = fn; },
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    add(item) { this.children.push(item); },
    showModal() { this.open = true; }, close() { this.open = false; this.onClose?.(); }, click() { return this.clickHandler?.(); }
  });
  return elements.get(id);
}
let next = 0, fail = false;
const requests = [], revoked = [], handlers = {};
const person = {id:1, unknown_id:'Unknown0001', status:'Unknown', sessions:2,
  first_seen:'2026-10-24T00:00:00Z', last_seen:'2026-10-24T01:00:00Z', samples:[8,9], naming_history:[]};
const context = vm.createContext({
  document: {getElementById: element, createElement: tag => element(tag+next++)},
  Option: function(text,value) { this.textContent=text; this.value=value; },
  URLSearchParams, AbortController,
  URL: {createObjectURL:()=> 'blob:test'+next++, revokeObjectURL:url=>revoked.push(url)},
  setTimeout:()=>1, clearTimeout(){},
  window: {confirm:()=>true, addEventListener:(type,fn)=>{ handlers[type]=fn; }},
  fetch: async (url,options) => {
    requests.push({url,options});
    return {ok:!fail,status:fail?401:200, blob:async()=>({}), json:async()=> url.includes('identify') ?
      {message:'Identity confirmed and enrolled for normal access.'} :
      {people:[person], identities:[{id:4,name:'Popy'}], retention_days:7,has_more:false}};
  }
});
vm.runInContext(fs.readFileSync(path.join(__dirname,'../src/static/unknown-history.js'),'utf8'),context);
const submit = id => element(id).submit({preventDefault(){}});
const flush = () => new Promise(resolve=>setImmediate(resolve));
(async()=>{
  assert.equal(requests.length,0,'A public visit must not request biometric history');
  element('people-password').value='123456789';
  await submit('people-unlock'); await flush();
  assert.equal(element('people-password').value,'');
  assert.equal(requests[0].options.headers.Authorization,'Bearer 123456789');
  assert.equal(requests[0].options.cache,'no-store');
  assert.equal(element('people-grid').children.length,1);
  await element('people-grid').children[0].click(); await flush();
  assert.equal(element('people-dialog').open,true);
  assert.equal(element('person-photos').children.length,2);
  element('memory-person-name').value='Popy';
  await submit('person-form');
  let saved=requests.find(r=>r.url.endsWith('/identify'));
  assert.equal(JSON.parse(saved.options.body).name,'Popy');
  assert.equal(element('people-dialog').open,false);
  await element('people-grid').children[0].click();
  element('person-profile').value='4';
  element('person-profile').change();
  assert.equal(element('memory-person-name').disabled,true);
  await submit('person-form');
  saved=requests.filter(r=>r.url.endsWith('/identify')).at(-1);
  assert.equal(JSON.parse(saved.options.body).identity_id,4);
  element('people-lock').click();
  assert.equal(element('people-grid').children.length,0);
  assert.equal(element('people-content').hidden,true);
  assert.ok(revoked.length>0,'Private image URLs must be released on lock');
  fail=true;
  element('people-password').value='wrong';
  await submit('people-unlock');
  assert.equal(element('people-unlock').hidden,false);
  assert.equal(element('people-grid').children.length,0);
  handlers.pagehide();
  console.log('Unknown history UI tests passed: private loading, images, naming, explicit linking, lock and invalid password.');
})().catch(error=>{console.error(error);process.exitCode=1;});

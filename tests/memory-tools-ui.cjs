const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const nodes = new Map();
let serial = 0;
function node(id) {
  if (!nodes.has(id)) nodes.set(id, {
    textContent: '', value: '', options: [], children: [],
    replaceChildren(...items) { this.children = items; this.options = items; this.textContent = ''; },
    addEventListener() {}, setAttribute() {},
  });
  return nodes.get(id);
}
const context = {
  console, setInterval() {}, matchMedia: () => ({matches: false}),
  document: {getElementById: node, querySelector: node, querySelectorAll: () => [],
    createElement: () => node('created-' + ++serial), addEventListener() {}},
  fetch: async () => ({ok: true, json: async () => ({state: 'unloaded', admin: false})}),
};
vm.createContext(context);
vm.runInContext(fs.readFileSync('static/chat.js', 'utf8'), context);
const event = {preventDefault() {}};
(async () => {
  // Allow the initial asynchronous session refresh to finish first.
  await new Promise(resolve => setImmediate(resolve));
  vm.runInContext('session={admin:true,csrf:"test-csrf"}', context);
  node('memory-text').value = 'Alice is CTO.';
  context.fetch = async (url, options) => {
    assert.equal(url, '/api/memory/remember');
    assert.equal(options.headers['X-CSRF-Token'], 'test-csrf');
    assert.equal(JSON.parse(options.body).text, 'Alice is CTO.');
    return {ok:true,json:async()=>({fact:{text:'Alice is CTO.'}})};
  };
  await context.rememberFact(event);
  assert.equal(node('memory-notice').textContent, 'Fact saved.');
  assert.equal(node('memory-text').value, '');
  node('memory-query').value = "What is Alice's role?";
  const hostile = '<img src=x onerror=alert(1)>';
  context.fetch = async url => {
    assert.equal(url, '/api/memory/recall?q=' + encodeURIComponent(node('memory-query').value));
    return {ok:true,json:async()=>({hits:[{text:hostile}]})};
  };
  await context.recallFacts(event);
  assert.equal(node('memory-results').children[0].textContent, hostile);
  assert.equal(node('memory-results').children[0].innerHTML, undefined);
  let resolve;
  context.fetch = () => new Promise(done => {resolve=done;});
  const pending = context.recallFacts(event);
  vm.runInContext('session={admin:false};paintSession()', context);
  assert.equal(node('memory-results').children.length, 0);
  resolve({ok:true,json:async()=>({hits:[{text:'private result after logout'}]})});
  await pending;
  assert.equal(node('memory-results').children.length, 0);
  assert.equal(node('memory-query').value, '');
  vm.runInContext('session={admin:true}', context);
  node('memory-results').replaceChildren(node('private-row'));
  context.fetch = async () => ({ok:false,status:401,headers:{get:()=>null},json:async()=>({error:'Sign in as the administrator first.'})});
  await context.recallFacts(event);
  assert.equal(node('memory-results').children.length,0);
  assert.equal(vm.runInContext('session.admin',context),false);
  console.log('Memory controls save/recall, render plain text, and clear private results after logout or session expiry.');
})().catch(error => {console.error(error);process.exit(1);});

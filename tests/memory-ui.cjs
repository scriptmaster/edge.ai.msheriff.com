const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const elements = new Map();
const node = id => {
 if (!elements.has(id)) elements.set(id,{textContent:'',className:'',value:'B',options:[{value:'A'},{value:'B'}],replaceChildren(...items){this.options=items;},addEventListener(){},setAttribute(){},querySelector(){return node('nested');}});
 return elements.get(id);
};
const sandbox={console,document:{getElementById:node,querySelector:node,querySelectorAll:()=>[],addEventListener(){}},fetch:async()=>({ok:true,json:async()=>({state:'unloaded',model:'Model B'})}),setInterval(){},matchMedia:()=>({matches:false})};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('static/chat.js','utf8'),sandbox);
for (const [percent,color] of [[40,'green'],[25,'green'],[24.9,'yellow'],[5,'yellow'],[4.9,'red'],[0,'red']]) {
 vm.runInContext(`status={state:'unloaded',model:'Model A',system_free_percent:${percent}};paintStatus();`,sandbox);
 assert.equal(node('memory-free').className,`memory-free ${color}`);
 assert.equal(node('memory-free').textContent,`(Free: ${percent.toFixed(1)}%)`);
}
vm.runInContext("session={admin:true};adminModels=[{id:'A',name:'private-model-name',speed:{avg_seconds:0.1918}}];paintAdminModels();",sandbox);
assert(node('model-choice').options[0].textContent.includes('private-model-name'));
assert(node('model-choice').options[0].textContent.includes('≈0.19 s'));
vm.runInContext('session={admin:false};paintSession();',sandbox);
assert(!node('model-choice').options[0].textContent.includes('private-model-name'));
assert.equal(node('model-controls').disabled,true);
assert.equal(node('open-admin').hidden,false);
vm.runInContext('session={admin:true};paintSession();',sandbox);
assert.equal(node('model-controls').disabled,false);
assert.equal(node('open-admin').hidden,true);
assert.equal(node('mobile-admin').textContent,'Controls');
vm.runInContext("status={state:'unloaded',model:'Model B'};paintStatus();",sandbox);
assert.equal(node('message').placeholder,'Write a question');
assert.equal(node('composer-hint').textContent,'Enter to send · Shift + Enter for a new line');
console.log('RAM thresholds, admin privacy and simplified model controls pass.');

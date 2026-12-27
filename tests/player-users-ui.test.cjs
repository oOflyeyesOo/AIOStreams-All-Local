const test=require('node:test');const assert=require('node:assert/strict');const fs=require('fs');const vm=require('vm');
function harness(reply, opts={}){
 class Node{constructor(){this.children=[];this.handlers={};this.value='';this.open=false;this.disabled=false;this.hidden=false;this.textContent='';this.dataset={};this.attributes={};}append(...items){this.children.push(...items)}replaceChildren(...items){this.children=items;this.textContent=''}setAttribute(k,v){this.attributes[k]=v}focus(){}querySelectorAll(){return this.children.flatMap(c=>typeof c==='object'?[c,...c.querySelectorAll()]:[])}addEventListener(k,h){this.handlers[k]=h}}
 const ids=['player-users','player-users-list','player-users-status','player-users-form','player-user-name','player-users-refresh','open-player-users'];
 if(opts.withExtras){ids.push('player-users-count-badge','player-users-toolbar','player-users-search','player-users-search-clear','player-users-filter-count','player-users-copy-owner-uuid');}
 if(opts.withPeople){ids.push('people-list','people-status','people-form','people-name','people-tier','people-refresh');}
 const nodes=new Map(ids.map(id=>[id,new Node()]));
 nodes.get('player-users').children=[nodes.get('player-users-form'),nodes.get('player-users-list'),nodes.get('player-users-status'),nodes.get('player-users-refresh')];
 const calls=[],copied=[];
 const copyFn=opts.copyFn||((v)=>{copied.push(v);return true;});
 const win={confirm:()=>true};
 if(opts.copyPlayerCred)win.copyPlayerCred=opts.copyPlayerCred;
 const docHandlers={};
 const ctx={document:{getElementById:id=>nodes.get(id),createElement:()=>new Node(),addEventListener:(k,h)=>{docHandlers[k]=h;}},URL,window:win,api:async(...args)=>{calls.push(args);return reply(...args)},copyToClipboard:copyFn};
 vm.runInNewContext(fs.readFileSync('assets/player-users.js','utf8'),ctx);
 return{nodes,calls,copied,async load(){nodes.get('player-users').hidden=false;await docHandlers['portal:navigation']()},async navigate(){await docHandlers['portal:navigation']()},async submit(name){nodes.get('player-user-name').value=name;return nodes.get('player-users-form').handlers.submit({preventDefault(){}})}};
}
const response={success:true,enabled:true,pinSignInEnabled:true,revision:'rev1',users:[]};
test('users load only on demand; creates include revision and display PIN only once',async()=>{
 const h=harness(async(path,opts)=>opts?{...response,pin:'12345678',inviteUrl:'https://watch.example/jellyfin/p/abc/web/'}:response);
 assert.equal(h.calls.length,0);await h.load();await h.submit('Alex');
 assert.deepEqual(JSON.parse(h.calls[1][1].body),{action:'create',name:'Alex',expectedRevision:'rev1'});
 assert.ok(h.nodes.get('player-users-status').children.some(x=>x.textContent==='12345678'));
 h.nodes.get('player-users').hidden=true;await h.navigate();assert.equal(h.nodes.get('player-users-status').children.length,0);
});
test('failed writes require refresh and never automatically retry',async()=>{
 const h=harness(async(p,o)=>{if(o)throw Error('Configuration changed');return response});await h.load();await h.submit('Alex');await h.submit('Alex');
 assert.equal(h.calls.length,2);assert.match(h.nodes.get('player-users-status').textContent,/Refresh/);
});
test('unsupported PIN sign-in cannot submit and invalid names never reach server',async()=>{
 const h=harness(async()=>({...response,pinSignInEnabled:false}));await h.load();await h.submit('Alex');assert.equal(h.calls.length,1);
 const valid=harness(async()=>response);await valid.load();await valid.submit('a'.repeat(33));assert.equal(valid.calls.length,1);
});
test('names are text, household profiles are read-only, and unsafe links are not copied',async()=>{
 const h=harness(async()=>({...response,users:[{id:'house',name:'<img src=x>',inviteUrl:'javascript:alert(1)',isolated:false}]}));await h.load();
 const row=h.nodes.get('player-users-list').children[0];assert.equal(row.children[0].textContent,'<img src=x>');
 assert.equal(row.children.find(x=>x.className==='player-user-actions').children.length,0);assert.deepEqual(h.copied,[]);
});

test('shared owner history requires explicit confirmation and uses the revision-protected action',async()=>{
 const h=harness(async()=>({...response,users:[{id:'guest',name:'Alex',isolated:true,history:'own'}]}));
 await h.load();
 const row=h.nodes.get('player-users-list').children[0];
 const details=row.children.find(x=>x.className==='player-user-access');
 assert.match(details.children.map(x=>x.textContent).join(' '),/does not grant access/);
 const share=details.children.find(x=>x.textContent==='Share owner history');
 await share.handlers.click();
 assert.deepEqual(JSON.parse(h.calls[1][1].body),{action:'set_history',id:'guest',history:'shared',expectedRevision:'rev1'});
});

test('summary badge, empty state, PIN/history badges, and unsafe serverUrl filtering work cleanly',async()=>{
 const h=harness(async()=>({...response,maxUsers:20,users:[]}),{withExtras:true});
 await h.load();
 const badge=h.nodes.get('player-users-count-badge');
 assert.equal(badge.textContent,'0 / 20 profiles');
 assert.equal(badge.dataset.state,'empty');
 assert.equal(h.nodes.get('player-users-toolbar').hidden,true);
 assert.equal(h.nodes.get('player-users-list').children[0].className,'player-users-empty');

 const populated=harness(async()=>({
  ...response,
  maxUsers:20,
  users:[
   {id:'guest-111',name:'Alex',isolated:true,hasPin:true,history:'own',inviteUrl:'https://watch.example/jellyfin/p/abc/web/',serverUrl:'https://watch.example/jellyfin/p/abc'},
   {id:'guest-222',name:'Sam',isolated:true,hasPin:false,history:'shared',inviteUrl:'https://watch.example/jellyfin/p/def/web/',serverUrl:'javascript:alert(1)'}
  ]
 }),{withExtras:true});
 await populated.load();
 assert.equal(populated.nodes.get('player-users-count-badge').textContent,'2 / 20 profiles');
 assert.equal(populated.nodes.get('player-users-count-badge').dataset.state,'ready');
 assert.equal(populated.nodes.get('player-users-toolbar').hidden,false);

 const firstRow=populated.nodes.get('player-users-list').children[0];
 const firstMeta=firstRow.children.find(x=>x.className==='player-user-meta');
 assert.ok(firstMeta.children.some(x=>x.textContent==='PIN configured'));
 assert.ok(firstMeta.children.some(x=>x.textContent==='Separate history'));
 assert.ok(firstMeta.children.some(x=>x.textContent==='guest-111'));
 const firstActions=firstRow.children.find(x=>x.className==='player-user-actions');
 assert.ok(firstActions.children.some(x=>x.textContent==='Copy server URL'));
 assert.ok(firstActions.children.some(x=>x.textContent==='Copy profile ID'));
 assert.ok(firstActions.children.some(x=>x.textContent==='Open Web Player ↗'));

 const secondRow=populated.nodes.get('player-users-list').children[1];
 const secondMeta=secondRow.children.find(x=>x.className==='player-user-meta');
 assert.ok(secondMeta.children.some(x=>x.textContent==='No PIN set'));
 assert.ok(secondMeta.children.some(x=>x.textContent==='Shared owner history'));
 const secondActions=secondRow.children.find(x=>x.className==='player-user-actions');
 assert.equal(secondActions.children.some(x=>x.textContent==='Copy server URL'),false);
});

test('inline copy feedback triggers only when clipboard copy succeeds',async()=>{
 const h=harness(async()=>({
  ...response,
  users:[{id:'guest-111',name:'Alex',isolated:true,hasPin:true,history:'own',inviteUrl:'https://watch.example/jellyfin/p/abc/web/',serverUrl:'https://watch.example/jellyfin/p/abc'}]
 }),{withExtras:true});
 await h.load();
 const row=h.nodes.get('player-users-list').children[0];
 const feedback=row.children.find(x=>x.className==='player-user-copy-feedback');
 const actions=row.children.find(x=>x.className==='player-user-actions');
 const copyId=actions.children.find(x=>x.textContent==='Copy profile ID');
 await copyId.handlers.click({currentTarget:copyId});
 assert.deepEqual(h.copied,['guest-111']);
 assert.equal(feedback.textContent,'Profile ID copied ✓');
 assert.equal(copyId.dataset.copied,'true');

 const failing=harness(async()=>({
  ...response,
  users:[{id:'guest-111',name:'Alex',isolated:true,hasPin:true,history:'own',inviteUrl:'https://watch.example/jellyfin/p/abc/web/'}]
 }),{withExtras:true,copyFn:()=>false});
 await failing.load();
 const failRow=failing.nodes.get('player-users-list').children[0];
 const failFeedback=failRow.children.find(x=>x.className==='player-user-copy-feedback');
 const failBtn=failRow.children.find(x=>x.className==='player-user-actions').children.find(x=>x.textContent==='Copy profile ID');
 await failBtn.handlers.click({currentTarget:failBtn});
 assert.equal(failFeedback.textContent,'');
 assert.equal(failBtn.dataset.copied,undefined);
});

test('search filter narrows profiles, renders clearable empty match state, and owner UUID button delegates safely',async()=>{
 const ownerCopies=[];
 const h=harness(async()=>({
  ...response,
  users:[
   {id:'guest-111',name:'Alex',isolated:true,hasPin:true,history:'own',inviteUrl:'https://watch.example/jellyfin/p/abc/web/'},
   {id:'guest-222',name:'Sam',isolated:true,hasPin:false,history:'shared',inviteUrl:'https://watch.example/jellyfin/p/def/web/'}
  ]
 }),{withExtras:true,copyPlayerCred:(which,btn)=>{ownerCopies.push({which,btn});return true;}});
 await h.load();
 const search=h.nodes.get('player-users-search');
 search.value='sam';
 search.handlers.input();
 assert.equal(h.nodes.get('player-users-list').children.length,1);
 assert.equal(h.nodes.get('player-users-list').children[0].children[0].textContent,'Sam');
 assert.equal(h.nodes.get('player-users-filter-count').textContent,'Showing 1 of 2');
 assert.equal(h.nodes.get('player-users-search-clear').hidden,false);

 search.value='nobody-here';
 search.handlers.input();
 const noMatch=h.nodes.get('player-users-list').children[0];
 assert.equal(noMatch.className,'player-users-empty player-users-empty--filtered');
 const resetBtn=noMatch.children.find(x=>x.textContent==='Clear filter');
 resetBtn.handlers.click();
 assert.equal(search.value,'');
 assert.equal(h.nodes.get('player-users-list').children.length,2);

 const ownerBtn=h.nodes.get('player-users-copy-owner-uuid');
 ownerBtn.handlers.click({currentTarget:ownerBtn});
 assert.equal(ownerCopies.length,1);
 assert.equal(ownerCopies[0].which,'user');
});

test('index.html renders player-users as a normal section without details and renders pairing callout',()=>{
 const html=fs.readFileSync('index.html','utf8');
 const start=html.indexOf('<section id="player-users"');
 const firstClose=html.indexOf('</section>',start);
 assert.ok(start!==-1 && firstClose!==-1);
 const block=html.slice(start,firstClose+10);
 assert.match(block,/player-users-count-badge/);
 assert.match(block,/player-users-pairing-callout/);
 assert.match(block,/UUID or alias/);
 assert.match(block,/manifest\.json/);
 assert.equal(block.includes('<details'),false,'#player-users must not use or nest <details> in index.html');
});

test('copyValue catches thrown clipboard errors without showing copied feedback',async()=>{
 const h=harness(async()=>({
  ...response,
  users:[{id:'guest-111',name:'Alex',isolated:true,hasPin:true,history:'own',inviteUrl:'https://watch.example/jellyfin/p/abc/web/'}]
 }),{withExtras:true,copyFn:()=>{throw new Error('clipboard denied');}});
 await h.load();
 const row=h.nodes.get('player-users-list').children[0];
 const feedback=row.children.find(x=>x.className==='player-user-copy-feedback');
 const copyId=row.children.find(x=>x.className==='player-user-actions').children.find(x=>x.textContent==='Copy profile ID');
 const res=await copyId.handlers.click({currentTarget:copyId});
 assert.equal(res,false);
 assert.equal(feedback.textContent,'');
 assert.equal(copyId.dataset.copied,undefined);
});

test('peopleMutate checks success flag and falls back when aliasWebPlayerUrl is invalid',async()=>{
 const h=harness(async(path,opts)=>{
  if(path==='/api/people'&&opts)return {success:false,error:'Alias conflict'};
  if(path==='/api/people')return {
   success:true,
   people:[{
    id:'alex',name:'Alex',tier:'locked',alias:'alex',
    aliasWebPlayerUrl:'javascript:alert(1)',
    webPlayerUrl:'https://watch.example/jellyfin/u/enc/web/',
    aliasManifestUrl:'javascript:alert(2)',
    manifestUrl:'https://watch.example/stremio/u/enc/manifest.json'
   }]
  };
  return response;
 },{withPeople:true});
 await h.load();
 await new Promise(resolve=>setImmediate(resolve));
 const row=h.nodes.get('people-list').children[0];
 const actions=row.children.find(x=>x.className==='player-user-actions');
 const openLink=actions.children.find(x=>x.textContent==='Open Web Player ↗');
 assert.equal(openLink.href,'https://watch.example/jellyfin/u/enc/web/');

 const nameInput=h.nodes.get('people-name');
 nameInput.value='Sam';
 await h.nodes.get('people-form').handlers.submit({preventDefault(){}});
 assert.equal(nameInput.value,'Sam');
 assert.equal(h.nodes.get('people-status').dataset.state,'error');
 assert.equal(h.nodes.get('people-status').textContent,'Alias conflict');
});

test('address-setup does not treat public IPv6 literals as LAN and validates ports',()=>{
 const {inspectAddress}=require('../assets/address-setup.js');
 assert.equal(inspectAddress('http://localhost:3001','https://[2001:db8::1]:8088',3001).suggestion,'');
 assert.equal(inspectAddress('http://localhost:3001','https://[fd00::1]:8088',3001).suggestion,'http://[fd00::1]:3001');
 assert.equal(inspectAddress('http://localhost:3001','https://192.168.1.10:8088',0).suggestion,'');
 assert.equal(inspectAddress('http://localhost:3001','https://192.168.1.10:8088',70000).suggestion,'');
 assert.equal(inspectAddress('http://localhost:3001','https://192.168.1.10:8088','abc').suggestion,'');
 assert.equal(inspectAddress('http://localhost:3001','https://192.168.1.10:8088',3001).suggestion,'http://192.168.1.10:3001');
});

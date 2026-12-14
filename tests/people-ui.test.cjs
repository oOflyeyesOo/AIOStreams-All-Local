const test=require('node:test');const assert=require('node:assert/strict');const fs=require('fs');const vm=require('vm');
function harness(reply){
 class Node{constructor(){this.children=[];this.handlers={};this.value='';this.open=false;this.disabled=false;this.hidden=false;this.textContent='';this.dataset={};this.attributes={};}append(...items){this.children.push(...items)}replaceChildren(...items){this.children=items;this.textContent=''}setAttribute(k,v){this.attributes[k]=v}focus(){}querySelectorAll(){return this.children.flatMap(c=>typeof c==='object'?[c,...c.querySelectorAll()]:[])}addEventListener(k,h){this.handlers[k]=h}}
 const ids=['player-users','player-users-list','player-users-status','player-users-form','player-user-name','player-users-refresh','open-player-users','people-list','people-status','people-form','people-name','people-tier','people-refresh'];
 const nodes=new Map(ids.map(id=>[id,new Node()]));
 nodes.get('player-users').children=[nodes.get('player-users-form'),nodes.get('player-users-list'),nodes.get('player-users-status'),nodes.get('player-users-refresh')];
 const calls=[],copied=[];
 const docHandlers={};
 const ctx={document:{getElementById:id=>nodes.get(id),createElement:()=>new Node(),addEventListener:(k,h)=>{docHandlers[k]=h;}},URL,window:{confirm:()=>true},api:async(...args)=>{calls.push(args);return reply(...args)},copyToClipboard:(v)=>{copied.push(v);return true;}};
 vm.runInNewContext(fs.readFileSync('assets/player-users.js','utf8'),ctx);
 return{nodes,calls,copied,async load(){nodes.get('player-users').hidden=false;await docHandlers['portal:navigation']();},rowActions(i=0){return nodes.get('people-list').children[i].children.find(x=>x.className==='player-user-actions');}};
}
const alex={id:'alex',name:'Alex',tier:'locked',uuid:'u1',alias:'alex',aliasWebPlayerUrl:'https://watch.example/jellyfin/u/alex/web/',aliasManifestUrl:'https://watch.example/stremio/u/alex/manifest.json',aliasConfigureUrl:'https://watch.example/stremio/u/alex/configure',webPlayerUrl:'https://watch.example/jellyfin/u1/enc/web/',manifestUrl:'https://watch.example/stremio/u1/enc/manifest.json'};
const base={success:true,enabled:true,pinSignInEnabled:true,revision:'rev1',users:[],people:[alex]};

test('people render from the piggybacked player-users response with short alias links',async()=>{
 const h=harness(async()=>base);await h.load();
 assert.equal(h.calls.length,1);assert.equal(h.calls[0][0],'/api/player-users');
 const row=h.nodes.get('people-list').children[0];
 assert.equal(row.children[0].textContent,'Alex');
 const meta=row.children.find(x=>x.className==='player-user-meta');
 assert.ok(meta.children.some(x=>x.textContent==='Locked'));
 assert.ok(meta.children.some(x=>x.textContent==='/alex'));
 const actions=h.rowActions();
 assert.ok(actions.children.some(x=>x.textContent==='Copy short install link'));
 const open=actions.children.find(x=>x.textContent==='Open Web Player ↗');
 assert.equal(open.href,'https://watch.example/jellyfin/u/alex/web/');
});

test('copy short install link copies the alias manifest URL',async()=>{
 const h=harness(async()=>base);await h.load();
 const btn=h.rowActions().children.find(x=>x.textContent==='Copy short install link');
 await btn.handlers.click({currentTarget:btn});
 assert.deepEqual(h.copied,['https://watch.example/stremio/u/alex/manifest.json']);
});

test('create submits name and tier to /api/people and clears the name',async()=>{
 const sam={...alex,id:'sam',name:'Sam',tier:'customizer',alias:'sam'};
 const h=harness(async(p,o)=>o?{success:true,action:'create',people:[sam]}:{...base,people:[]});
 await h.load();
 h.nodes.get('people-name').value='Sam';h.nodes.get('people-tier').value='customizer';
 await h.nodes.get('people-form').handlers.submit({preventDefault(){}});
 assert.equal(h.calls[1][0],'/api/people');
 assert.deepEqual(JSON.parse(h.calls[1][1].body),{action:'create',name:'Sam',tier:'customizer'});
 assert.equal(h.nodes.get('people-name').value,'');
 assert.equal(h.nodes.get('people-list').children[0].children[0].textContent,'Sam');
});

test('invalid person names never reach the server',async()=>{
 const h=harness(async()=>base);await h.load();
 h.nodes.get('people-name').value='x'.repeat(33);
 await h.nodes.get('people-form').handlers.submit({preventDefault(){}});
 assert.equal(h.calls.length,1);
 assert.match(h.nodes.get('people-status').textContent,/1 and 32/);
});

test('remove person deletes by id through /api/people',async()=>{
 const h=harness(async(p,o)=>o?{success:true,action:'delete',people:[]}:base);
 await h.load();
 const btn=h.rowActions().children.find(x=>x.textContent==='Remove person');
 await btn.handlers.click();
 assert.deepEqual(JSON.parse(h.calls[1][1].body),{action:'delete',id:'alex'});
 assert.match(h.nodes.get('people-list').children[0].textContent,/No person profiles yet/);
});

test('unsafe person links are never offered',async()=>{
 const evil={id:'eve',name:'Eve',tier:'locked',alias:'eve',aliasWebPlayerUrl:'javascript:alert(1)',aliasManifestUrl:'javascript:alert(1)'};
 const h=harness(async()=>({...base,people:[evil]}));await h.load();
 const texts=h.rowActions().children.map(x=>x.textContent);
 assert.deepEqual(texts,['Remove person']);
});

test('index.html hosts the people block without nested details',()=>{
 const html=fs.readFileSync('index.html','utf8');
 const start=html.indexOf('id="people-configs"');
 const list=html.indexOf('id="player-users-list"');
 const callout=html.indexOf('player-users-pairing-callout');
 assert.ok(start>list && callout>start);
 const block=html.slice(start,callout);
 assert.match(block,/id="people-form"/);assert.match(block,/id="people-tier"/);
 assert.match(block,/customizer/);assert.equal(block.includes('<details'),false);
});

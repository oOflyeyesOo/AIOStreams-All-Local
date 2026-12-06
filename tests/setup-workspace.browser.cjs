const {chromium}=require('/runner/node_modules/playwright');
const fs=require('node:fs');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 try {
  const page=await browser.newPage(); const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{window.EventSource=class {addEventListener(){} close(){}};});
  const env={BASE_URL:'http://192.168.1.50:3001',AIOMETADATA_HOST:'http://192.168.1.50:4005',configuredKeys:[],ports:{aiostreams:3001,aiometadata:4005},STREAMING_MODE:'hybrid',USENET_ENABLED:'true',USENET_HOST:'news.primary.example',USENET_PORT:'563',USENET_USER:'fixture',USENET_CONNECTIONS:'10',USENET_SSL:'true',USENET_PASSWORD_SAVED:true,USENET_PRIORITY:'2',USENET_EXTRA_SERVERS:[{id:'fixture-server',host:'news.backup.example',port:'563',username:'fixture',connections:'10',tls:true,backupOnly:true,secretSaved:true,priority:3}],USENET_EXTRA_INDEXERS:[]};
  await page.route('http://fixture/**',async route=>{
   const path=new URL(route.request().url()).pathname;
   if(path.startsWith('/api/')) {
    const data=path==='/api/env'?env:path==='/api/integrations'?{integrations:[]}:path==='/api/setup-status'?{status:'idle',logs:[]}:path==='/api/manifest-info'?{baseUrl:env.BASE_URL}:path==='/api/maintenance'?{backups:[]}:{ready:false,checks:[],services:[]};
    return route.fulfill({json:data});
   }
   const file=path==='/'?'/app/index.html':'/app'+path;
   if(!fs.existsSync(file)) return route.fulfill({status:404,body:''});
   return route.fulfill({body:fs.readFileSync(file),contentType:path.endsWith('.css')?'text/css':path.endsWith('.js')?'application/javascript':'text/html'});
  });
  for(const width of [1440,390]) {
   await page.setViewportSize({width,height:900});await page.goto('http://fixture/?viewport='+width+'#setup');
   await page.getByRole('button',{name:'Edit news.primary.example',exact:true}).waitFor();
   await page.getByRole('button',{name:'Edit news.primary.example',exact:true}).click();
   assert.equal(await page.locator('#usenet-priority').inputValue(),'2');
   await page.locator('#usenet-priority').fill('4');
   await page.getByRole('button',{name:'Finish editing news.primary.example',exact:true}).click();
   await page.locator('.setup-section-nav a[href="#step-addon-catalogs"]').click();
   assert.equal(await page.locator('#usenet-priority').inputValue(),'4');
   await page.locator('.setup-section-nav a[href="#step-streaming-providers"]').click();
   await page.locator('#step-streaming-providers .quick-setting-location[href="#quick-settings"]').click();
   await page.locator('#mode-debrid').click();assert.equal(await page.locator('#usenet-primary-container').evaluate(el=>getComputedStyle(el).display),'none');
   await page.locator('#mode-hybrid').click();assert.equal(await page.locator('#usenet-primary-container').evaluate(el=>getComputedStyle(el).display),'block');
   await page.getByRole('link',{name:'Full Setup',exact:true}).click();
   await page.locator('.setup-section-nav a[href="#step-streaming-providers"]').click();
   await page.locator('#add-usenet-server').click();
   const row=page.locator('#extra-usenet-servers > fieldset').last();
   assert.equal(await row.locator('[data-source-field="backupOnly"]').isChecked(),false);
   assert.equal(await row.locator('[data-source-field="priority"]').inputValue(),'0');
   await row.getByRole('button',{name:'Remove server'}).click();
   await page.locator('.setup-section-nav a[href="#step-admin-network"]').click();
   await page.locator('#scope-remote').click();assert.equal(await page.locator('#base-url').inputValue(),env.BASE_URL);
   assert.equal(await page.locator('#remote-access-guide').isVisible(),true);
   assert.equal(await page.locator('#cf-tunnel-token').isVisible(),true);
   assert.equal(await page.locator('#proxy-snippet-container').isVisible(),false);
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);
   await page.locator('#proxy-format').selectOption('nginx');
   assert.equal(await page.locator('#cloudflare-automation-panel').isVisible(),false);
   assert.equal(await page.locator('#proxy-snippet-container').isVisible(),true);
   await page.locator('#proxy-format').selectOption('cloudflare');
   assert.equal(await page.locator('#cf-tunnel-token').isVisible(),true);
   assert.equal(await page.locator('#proxy-snippet-container').isVisible(),false);
   await page.locator('#scope-local').click();assert.equal(await page.locator('#base-url').inputValue(),env.BASE_URL);
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);
  }
  assert.deepEqual(errors,[]);console.log('PASS full-app Setup: desktop/mobile, account priority, saved editor, new active server, mode switches and preserved edits');
 } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});

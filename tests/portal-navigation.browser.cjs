const { chromium } = require('/runner/node_modules/playwright');
const fs = require('node:fs');
(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 const page=await browser.newPage();
 await page.route('http://fixture/**', async route=>{
   const path=new URL(route.request().url()).pathname;
   const file=path==='/'?'/app/index.html':'/app'+path;
   if(path==='/assets/app.js'||path==='/assets/player-users.js') return route.fulfill({body:''});
   if(!fs.existsSync(file)) return route.fulfill({status:404,body:''});
   await route.fulfill({body:fs.readFileSync(file),contentType:path.endsWith('.css')?'text/css':path.endsWith('.js')?'application/javascript':'text/html'});
 });
 for(const width of [1440,390]) {
   await page.setViewportSize({width,height:900});
   await page.goto('http://fixture/');
   if(!await page.locator('#quick-settings').isVisible()) throw Error('Overview quick settings missing');
   for(const id of ['enable-torrentio','enable-dmm','zilean-pause-scraping','enable-remuxdb','jellyfin-enabled','aio-precache-next-episode','streaming-mode','aiometadata-template']){
     if(await page.locator(`#${id}`).count()!==1) throw Error(`Quick setting ${id} is missing or duplicated`);
     if(!await page.locator(`#${id}`).evaluate(el=>el.closest('#quick-settings'))) throw Error(`${id} is not in Overview quick settings`);
   }
   if(await page.locator('#aiometadata-template').getAttribute('form')!=='setup-form') throw Error('Moved preset selector lost its Setup form owner');
   await page.locator('#enable-torrentio').check();
   if(!await page.locator('#enable-torrentio').isChecked()) throw Error('Quick setting toggle did not preserve its value');
   await page.locator('a.topbar-nav-link[href="#setup"]').click();
   if(!await page.locator('a.quick-setting-location[href="#quick-settings"]').count()) throw Error('Setup quick-settings shortcut missing');
   await page.locator('#base-url').fill('http://192.168.1.50:3001');
   await page.locator('a.topbar-nav-link[href="#integrations"]').click();
   if(await page.locator('#setup').isVisible()) throw Error('Setup remains visible on Services');
   await page.goBack();
   if(await page.locator('#base-url').inputValue()!=='http://192.168.1.50:3001') throw Error('Form state lost');
   await page.goto('http://fixture/#player-users');
   if(!await page.locator('#player-users-form').isVisible()) throw Error('Users deep link hidden');
   await page.locator('a.topbar-nav-link[href="#maintenance"]').click();
   if(!await page.locator('#maintenance').isVisible()) throw Error('Tools hidden');
   if(await page.locator('#startup-readiness').isVisible()) throw Error('Overview leaked into Tools');
   await page.locator('a[href="#portal-task-storage"]').click();
   if(!await page.locator('#clean-cache').isVisible() || await page.locator('#btn-refresh-backups').isVisible()) throw Error('Tools task isolation failed');
   await page.locator('a.topbar-nav-link[href="#operations"]').click();
   if(!await page.locator('#run-diagnostics').isVisible() || await page.locator('#btn-test-reachability').isVisible()) throw Error('Diagnostics task isolation failed');
   await page.goto('http://fixture/#validate-provider');
   if(!await page.locator('#validate-provider').isVisible()) throw Error('Diagnostic deep link hidden');
   if(!await page.locator('#portal-status-summary').isVisible()) throw Error('Status summary missing');
   if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1)) { console.log(await page.evaluate(()=>Array.from(document.querySelectorAll('body *')).filter(e=>e.getBoundingClientRect().right>innerWidth+1 && e.getBoundingClientRect().width>0).map(e=>[e.tagName,e.id,e.className,e.getBoundingClientRect().width]).slice(0,20))); throw Error('Page overflows at '+width); };
 }
 await browser.close(); console.log('Desktop/mobile navigation, deep links, history and unsaved state passed');
})().catch(e=>{console.error(e);process.exit(1)});

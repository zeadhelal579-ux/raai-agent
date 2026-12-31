(async () => {
const { chromium } = require('playwright');
const browser=await chromium.launch({headless:true,executablePath:process.env.PREVIEW_CHROME,args:['--no-sandbox']});
for(const width of [1440,390]){
 const p=await browser.newPage({viewport:{width,height:930}});const errors=[];p.on('pageerror',e=>errors.push(e.message));
 await p.goto(process.argv[2] || 'http://127.0.0.1:9313/');await p.getByRole('button',{name:'زياد · Enter demo'}).click();
 await p.getByRole('heading',{name:'Pilot and business model'}).waitFor();
 await p.getByRole('button',{name:'1',exact:true}).first().click();await p.getByRole('heading',{name:'Source evidence'}).waitFor();await p.getByRole('button',{name:'Close evidence'}).click();
 await p.locator('textarea').first().fill('Compare pilot validation and pricing');await p.locator('textarea').first().press('Enter');await p.getByText('Compare pilot validation and pricing',{exact:true}).first().waitFor();
 if(width===390)await p.getByRole('button',{name:'Navigation'}).click();
 await p.getByRole('link',{name:'Library'}).click();await p.getByRole('heading',{name:'Project library'}).waitFor();
 await p.getByRole('searchbox').first().fill('pricing');await p.getByRole('button',{name:'Search',exact:true}).click();await p.getByText('Pricing scenarios.csv',{exact:false}).first().waitFor();

 if(width===390)await p.getByRole('button',{name:'Navigation'}).click();
 await p.getByRole('link',{name:'Review'}).click();await p.getByRole('heading',{name:'Review changes'}).waitFor();await p.getByRole('button',{name:'Approve',exact:true}).click();await p.getByRole('button',{name:'Review selected'}).click();await p.getByRole('button',{name:'Apply selected'}).click();await p.getByText('Changes published to a new knowledge version.').waitFor();
 if(width===390)await p.getByRole('button',{name:'Navigation'}).click();
 await p.getByRole('link',{name:'Settings'}).click();await p.getByRole('heading',{name:'Settings',exact:true}).waitFor();await p.getByRole('button',{name:'Create backup'}).click();await p.getByText('Backup queued.').waitFor();
 if(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw Error('Overflow '+width);
 if(errors.length)throw Error(errors.join('; '));
 console.log('PASS',width,'login, chat, evidence, library, review, backup, settings');await p.close();
}
await browser.close();

})().catch(error => { console.error(error); process.exitCode=1; });

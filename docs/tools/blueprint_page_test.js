// blueprint.html: keyboard focus fills the panel, Enter on a block with a detail moves focus
// into that detail, theme buttons switch, no console errors, no page-wide horizontal scroll at 390 px.
const { chromium } = require('playwright');
(async()=>{
 const file = process.argv[2], shots = process.argv[3]; let fails = 0, checks = 0;
 const ok = (c, m) => { checks++; if (!c) { fails++; console.log('FAIL ' + m); } else console.log('ok   ' + m); };
 const b = await chromium.launch();
 for (const rm of ['reduce', 'no-preference']) {
  const p = await b.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: rm });
  const errs = []; p.on('pageerror', e => errs.push(String(e))); p.on('console', m => { if (m.type() === 'error') errs.push(m.text()); });
  await p.goto('file://' + file); await p.waitForTimeout(300);
  ok(errs.length === 0, `[${rm}] no console errors ${errs.join(' | ')}`);
  const nblk = await p.$$eval('svg .blk[data-key]', e => e.length);
  ok(nblk > 5, `[${rm}] ${nblk} focusable blocks`);
  // tab into the first block
  let found = false;
  for (let i = 0; i < 12 && !found; i++) { await p.keyboard.press('Tab'); found = await p.evaluate(() => !!document.activeElement.closest && !!document.activeElement.closest('.blk')); }
  ok(found, `[${rm}] Tab reaches a block`);
  const h = await p.$eval('#panel h2', e => e.textContent);
  ok(h && h !== 'How to read it', `[${rm}] focus fills the panel (${h})`);
  ok(await p.$$eval('svg .bus.on', e => e.length) > 0, `[${rm}] the view's port wires light up`);
  // a child block lights its own buses
  const kid = await p.evaluate(() => { const g = [...document.querySelectorAll('.blk[data-key]')].find(e => !e.classList.contains('vf') && !e.classList.contains('self')); g.focus(); return g.dataset.key; });
  const lit = await p.$$eval('svg .bus.on', e => e.length);
  const want = await p.evaluate(k => [...document.querySelectorAll('svg .bus')].filter(b => b.dataset.a === k || b.dataset.b === k).length, kid);
  ok(lit === want && want > 0, `[${rm}] focusing ${kid.split('/').pop()} lights its ${want} buses (${lit})`);
  const rows = await p.$$eval('#panel table tr', e => e.length);
  ok(rows > 3, `[${rm}] panel lists area, ports and connections (${rows} rows)`);
  // Enter on a block with a detail
  const jumped = await p.evaluate(() => { const g = document.querySelector('.blk[data-jump]'); g.focus(); return g.dataset.jump; });
  await p.keyboard.press('Enter'); await p.waitForTimeout(rm === 'reduce' ? 50 : 900);
  const inside = await p.evaluate(j => !!document.activeElement.closest('#' + j), jumped);
  ok(inside, `[${rm}] Enter moves focus into ${jumped}`);
  await p.keyboard.press('Escape');
  ok(await p.$$eval('svg .on', e => e.length) === 0, `[${rm}] Escape clears the highlight`);
  if (rm === 'reduce') {
   const anim = await p.$eval('svg .draw .w', e => getComputedStyle(e).animationName);
   ok(anim === 'none', `[reduce] no ink-in animation (${anim})`);
  } else {
   const anim = await p.$eval('svg .draw .w', e => getComputedStyle(e).animationName);
   ok(anim === 'bp-ink', `[motion] ink-in animation runs (${anim})`);
  }
  await p.click('[data-t=dark]');
  const bgd = await p.evaluate(() => getComputedStyle(document.body).backgroundColor);
  await p.click('[data-t=light]');
  const bgl = await p.evaluate(() => getComputedStyle(document.body).backgroundColor);
  ok(bgd === 'rgb(10, 26, 51)' && bgl === 'rgb(31, 95, 191)', `[${rm}] theme buttons (${bgd} / ${bgl})`);
  await p.close();
 }
 const ph = await b.newPage({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1, colorScheme: 'dark' });
 await ph.goto('file://' + file); await ph.waitForTimeout(300);
 const sw = await ph.evaluate(() => document.documentElement.scrollWidth);
 ok(sw <= 390, `phone: no page-wide horizontal scroll (scrollWidth ${sw})`);
 if (shots) await ph.screenshot({ path: shots + '-phone.png' });
 const js = await b.newPage({ viewport: { width: 1440, height: 900 }, javaScriptEnabled: false });
 await js.goto('file://' + file);
 ok(await js.$$eval('svg .blk', e => e.length) > 5, 'no JavaScript: the sheet is still there');
 await b.close();
 console.log(`page_test: ${checks - fails}/${checks} checks`); process.exit(fails ? 1 : 0);
})();

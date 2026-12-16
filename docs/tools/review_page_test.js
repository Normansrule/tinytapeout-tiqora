// review.html in a real browser: every slide fits its 16:9 frame at three screen sizes,
// the keys and buttons move through the deck, the theme switches, no console errors,
// no page-wide horizontal scroll on a phone, and with no JavaScript every slide is still there.
// usage: node docs/tools/review_page_test.js /abs/path/review.html [shot-prefix]
const { chromium } = require('playwright');
(async () => {
 const file = process.argv[2], shots = process.argv[3]; let fails = 0, checks = 0;
 const ok = (c, m) => { checks++; if (!c) { fails++; console.log('FAIL ' + m); } else console.log('ok   ' + m); };
 const b = await chromium.launch();
 // anything inside a slide that pokes out of it, by more than a pixel
 const spill = () => {
  const s = document.querySelector('.slide.current'); const r = s.getBoundingClientRect(); const out = [];
  s.querySelectorAll('.inner *').forEach(e => { const q = e.getBoundingClientRect();
   if (q.width && q.height && (q.right > r.right + 1 || q.bottom > r.bottom + 1 || q.left < r.left - 1))
    out.push((e.className || e.tagName) + ' ' + Math.round(q.right - r.right) + ',' + Math.round(q.bottom - r.bottom)); });
  // and the text block may not run into the folio at the bottom
  const inner = s.querySelector('.inner'); const pad = parseFloat(getComputedStyle(inner).paddingBottom);
  [...inner.children].forEach(e => { const q = e.getBoundingClientRect(); if (getComputedStyle(e).position !== 'absolute' && q.height && q.bottom > r.bottom - pad + 2) out.push('into the folio: ' + (e.className || e.tagName)); });
  return out.slice(0, 3);
 };
 for (const [w, h, scheme] of [[1600, 900, 'dark'], [1280, 720, 'light'], [1920, 1080, 'dark']]) {
  const p = await b.newPage({ viewport: { width: w, height: h }, colorScheme: scheme, reducedMotion: 'reduce' });
  const errs = []; p.on('pageerror', e => errs.push(String(e))); p.on('console', m => { if (m.type() === 'error') errs.push(m.text()); });
  await p.goto('file://' + file); await p.waitForTimeout(200);
  const n = await p.$$eval('.slide', e => e.length);
  const bad = [];
  for (let i = 0; i < n; i++) {
   if (i) { await p.keyboard.press('ArrowRight'); await p.waitForTimeout(60); }
   const cur = await p.$$eval('.slide', e => e.findIndex(x => x.classList.contains('current')));
   if (cur !== i) bad.push(`ArrowRight reached ${cur + 1}, wanted ${i + 1}`);
   const s = await p.evaluate(spill);
   if (s.length) bad.push(`slide ${i + 1}: ${s.join('; ')}`);
   if (shots && w === 1600) await p.screenshot({ path: `${shots}-${String(i + 1).padStart(2, '0')}.png` });
  }
  ok(bad.length === 0, `[${w}x${h} ${scheme}] ${n} slides fit their frame and ArrowRight steps through them ${bad.slice(0, 4).join(' | ')}`);
  ok(errs.length === 0, `[${w}x${h}] no console errors ${errs.join(' | ')}`);
  if (w === 1600) {
   await p.keyboard.press('Home');
   ok(await p.evaluate(() => location.hash) === '#1', 'Home goes to slide 1');
   await p.keyboard.press('End');
   ok(await p.evaluate(() => location.hash) === '#' + n, `End goes to slide ${n}`);
   await p.click('#prev');
   ok(await p.evaluate(() => location.hash) === '#' + (n - 1), 'the back button steps back');
   await p.evaluate(() => { location.hash = '#3'; }); await p.waitForTimeout(80);
   ok(await p.$$eval('.slide', e => e.findIndex(x => x.classList.contains('current'))) === 2, 'a #3 link opens slide 3');
   await p.keyboard.press('o');
   ok(await p.evaluate(() => document.documentElement.classList.contains('overview')), 'O opens the overview');
   await p.click('.slide:nth-of-type(5)');
   ok(await p.evaluate(() => !document.documentElement.classList.contains('overview') && location.hash === '#5'), 'clicking a slide in the overview opens it');
   const bg0 = await p.evaluate(() => getComputedStyle(document.body).backgroundColor);
   await p.keyboard.press('t');
   const bg1 = await p.evaluate(() => getComputedStyle(document.body).backgroundColor);
   ok(bg0 !== bg1, `T switches the theme (${bg0} -> ${bg1})`);
   // print: one slide per page, every slide
   await p.emulateMedia({ media: 'print' });
   const shown = await p.$$eval('.slide', e => e.filter(x => getComputedStyle(x).visibility !== 'hidden' && getComputedStyle(x).display !== 'none').length);
   ok(shown === n, `print shows all ${n} slides (${shown})`);
   const pdf = await p.pdf({ width: '13.333in', height: '7.5in', printBackground: true, preferCSSPageSize: true });
   const pages = (pdf.toString('latin1').match(/\/Type\s*\/Page[^s]/g) || []).length;
   ok(pages === n, `print makes one page per slide (${pages} pages)`);
  }
  await p.close();
 }
 const ph = await b.newPage({ viewport: { width: 390, height: 844 }, colorScheme: 'dark' });
 await ph.goto('file://' + file); await ph.waitForTimeout(200);
 const sw = await ph.evaluate(() => document.documentElement.scrollWidth);
 ok(sw <= 390, `phone: no page-wide horizontal scroll (scrollWidth ${sw})`);
 if (shots) await ph.screenshot({ path: shots + '-phone.png' });
 const js = await b.newPage({ viewport: { width: 1440, height: 900 }, javaScriptEnabled: false });
 await js.goto('file://' + file);
 const vis = await js.$$eval('.slide', e => e.filter(x => getComputedStyle(x).visibility !== 'hidden').length);
 const all = await js.$$eval('.slide', e => e.length);
 ok(vis === all && all > 0, `no JavaScript: all ${all} slides are on the page, one under another (${vis} visible)`);
 await b.close();
 console.log(`review_page_test: ${checks - fails}/${checks} checks`); process.exit(fails ? 1 : 0);
})();

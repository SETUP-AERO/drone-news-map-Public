// Render a SETUP AERO Instagram reel (1080x1920 MP4, 30 fps, with sound) from a JSON spec.
// Usage: node scripts/ig_reel.js instagram/queue/2026-12-29/reel.json [more.json ...]
//        node scripts/ig_reel.js --stills <reel.json>   only a contact sheet, for a quick look
// Writes reel.mp4 next to each spec, and /tmp/ig_reel_<date>.jpg: a contact sheet to check by eye.
// Needs Playwright (Chromium), ffmpeg and Google Fonts access.
//
// Spec: { series: pick|d101|numbers|..., theme: dusk|night|day, source: "Source: DroneXL, Dec 2026", scenes: [...] }
// The first scene is the cover: one short, concrete sentence. Aim for 10-15 s in 4-6 scenes, ending on a question.
// Every scene: type, dur (seconds, default 2.6), actors, fx. Words in *...* get the series color.
//   hook     {lines: ["Americans ordered", "*47,000 ice creams*"], sub}
//   stat     {value: 100, from: 400, prefix, suffix, decimals, text}   number counts from -> value
//   step     {no: "1", title: "Detect", text}
//   text     {lines, sub}
//   list     {lines, items: ["name", ...]}
//   bars     {lines, items: [{label, value, display}]}
//   question {lines, sub}                             sub defaults to "Tell us in the comments"
// actors: [{kind: police|quad|delivery, label, labels: [cycling], payload: icecream|none, flip, from: [x,y,scale], to: [x,y,scale], dur}]
//   keep them around x 250-830, y 1000-1250 (text is above, the Reels caption covers everything below y 1500)
// fx: radar | scan (+ tags: ["FRIEND?", ...]) | jam | barrier
const { chromium } = require('playwright');
const { execFileSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const http = require('http');

const FPS = 30, SR = 44100, PAGES = 3;
const COLORS = { brief: '#ffb84d', company: '#6fb1ff', d101: '#c3a6ff', pick: '#ffb84d', korea: '#4fe0cb', numbers: '#8fdcff', safe: '#6ee79a' };

// Original synthesized sound: rotor hum, soft pad, pulse, whoosh and hit on every cut.
function sound(cuts, file, series) {
  const D = cuts.at(-1), n = Math.round(D * SR), L = new Float64Array(n), R = new Float64Array(n);
  let seed = 11; const rnd = () => (seed = seed * 16807 % 2147483647) / 1073741823.5 - 1;
  const add = (at, d, f, pan = 0) => { const i0 = Math.round(at * SR), m = Math.min(Math.round(d * SR), n - i0); for (let i = Math.max(0, -i0); i < m; i++) { const v = f(i / SR); L[i0 + i] += v * (1 - Math.max(pan, 0)); R[i0 + i] += v * (1 + Math.min(pan, 0)); } };
  const root = { pick: 110, d101: 98, numbers: 130.8 }[series] || 110, beat = { pick: .6, d101: .66, numbers: .5 }[series] || .6;
  for (const [f, pan, vol] of [[root * 1.36, .35, .028], [root * 1.05, .65, .024]]) {
    let ph = 0; for (let i = 0; i < n; i++) { const t = i / SR; ph += 2 * Math.PI * f * (1 + .03 * Math.sin(t * 1.7 + pan * 9)) / SR; let v = 0; for (let k = 1; k < 7; k++) v += Math.sin(ph * k + k) / k ** 1.4; v *= vol * (1 + .25 * Math.sin(2 * Math.PI * 23 * t)); L[i] += v * (1 - pan); R[i] += v * pan; }
  }
  for (let b = 0; b < D; b += beat) { add(b, .45, u => .42 * Math.sin(2 * Math.PI * (48 * u + 2.2 * (1 - Math.exp(-u * 30)))) * Math.exp(-u * 9)); let p = 0; add(b + beat / 2, .06, u => { const r = rnd(), v = r - p; p = r; return .05 * v * Math.exp(-u * 80); }, .3); }
  const chords = [[1, 1.5, 2], [.89, 1.335, 2.12], [.794, 1.19, 2], [1, 1.5, 2.245]];
  cuts.slice(0, -1).forEach((a, i) => {
    const d = cuts[i + 1] - a; add(a, d, u => { let v = 0; for (const k of chords[i % 4]) v += Math.sin(2 * Math.PI * root * k * u) + .4 * Math.sin(2 * Math.PI * root * k * 2.008 * u); return .045 * v * Math.min(1, u / .25, (d - u) / .12); });
    if (!i) return; let lp = 0; add(a - .3, .45, u => { lp += .16 * (rnd() - lp); return .5 * lp * Math.sin(Math.PI * u / .45) ** 2; });
    add(a, .8, u => .6 * Math.sin(2 * Math.PI * (42 * u + 2.2 * (1 - Math.exp(-u * 18)))) * Math.exp(-u * 5));
  });
  let max = 0; for (let i = 0; i < n; i++) { const fade = Math.min(1, i / 441, (n - i) / 441); L[i] = Math.tanh(L[i]) * fade; R[i] = Math.tanh(R[i]) * fade; max = Math.max(max, Math.abs(L[i]), Math.abs(R[i])); }
  const b = Buffer.alloc(44 + n * 4); b.write('RIFF', 0); b.writeUInt32LE(36 + n * 4, 4); b.write('WAVEfmt ', 8); b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(2, 22); b.writeUInt32LE(SR, 24); b.writeUInt32LE(SR * 4, 28); b.writeUInt16LE(4, 32); b.writeUInt16LE(16, 34); b.write('data', 36); b.writeUInt32LE(n * 4, 40);
  for (let i = 0; i < n; i++) { b.writeInt16LE(Math.round(L[i] / max * 26000), 44 + i * 4); b.writeInt16LE(Math.round(R[i] / max * 26000), 46 + i * 4); } fs.writeFileSync(file, b);
}

(async () => {
  const args = process.argv.slice(2), stills = args[0] === '--stills'; if (stills) args.shift();
  const dir = path.join(__dirname, 'ig_reel');
  const server = http.createServer((q, r) => { const svg = q.url === '/logo.svg'; r.writeHead(200, { 'content-type': svg ? 'image/svg+xml' : 'text/html' }); r.end(fs.readFileSync(path.join(dir, svg ? 'logo.svg' : 'stage.html'))); });
  await new Promise(ok => server.listen(0, '127.0.0.1', ok)); const base = `http://127.0.0.1:${server.address().port}/`;
  const browser = await chromium.launch();
  try {
    for (const f of args) {
      const spec = JSON.parse(fs.readFileSync(f, 'utf8')), color = COLORS[spec.series]; if (!color) throw new Error('unknown series ' + spec.series);
      const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'reel-')); let cuts;
      const pages = await Promise.all(Array.from({ length: PAGES }, async () => { const p = await browser.newPage(); await p.goto(base, { waitUntil: 'load' }); cuts = await p.evaluate(([s, c]) => setup(s, c, 'logo.svg'), [spec, color]); return p; }));
      const save = async (p, t, name) => fs.writeFileSync(path.join(tmp, name), Buffer.from((await p.evaluate(x => shot(x), t)).split(',')[1], 'base64'));
      const len = cuts.at(-1); if (len < 5 || len > 60) throw new Error(`${f}: ${len}s, keep reels between 5 and 60 s`);
      const at = [0, ...cuts.slice(0, -1).map((c, i) => c + (cuts[i + 1] - c) * .85)]; // cover + the end of every scene
      for (const [i, t] of at.entries()) await save(pages[0], t, `s${i}.jpg`);
      const sheet = path.join(os.tmpdir(), `ig_reel_${path.basename(path.dirname(path.resolve(f)))}.jpg`);
      execFileSync('ffmpeg', ['-y', '-v', 'error', '-i', path.join(tmp, 's%d.jpg'), '-vf', `scale=450:-1,tile=${Math.min(4, at.length)}x${Math.ceil(at.length / 4)}`, '-frames:v', '1', sheet]); console.log('look at', sheet);
      if (!stills) {
        const N = Math.round(len * FPS);
        await Promise.all(pages.map(async (p, k) => { for (let i = k; i < N; i += PAGES) await save(p, i / FPS, `f${String(i).padStart(4, '0')}.jpg`); }));
        sound(cuts, path.join(tmp, 'a.wav'), spec.series); const out = path.join(path.dirname(f), 'reel.mp4');
        execFileSync('ffmpeg', ['-y', '-v', 'error', '-framerate', String(FPS), '-i', path.join(tmp, 'f%04d.jpg'), '-i', path.join(tmp, 'a.wav'), '-vf', 'scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-c:v', 'libx264', '-crf', '19', '-c:a', 'aac', '-b:a', '128k', '-af', 'loudnorm=I=-14:TP=-1.5', '-ar', '48000', '-t', String(len), '-movflags', '+faststart', out]);
        console.log('wrote', out, len.toFixed(1) + 's', (fs.statSync(out).size / 1e6).toFixed(1) + 'MB');
      }
      await Promise.all(pages.map(p => p.close())); fs.rmSync(tmp, { recursive: true });
    }
  } finally { await browser.close(); server.close(); }
})().catch(e => { console.error(e); process.exit(1); });

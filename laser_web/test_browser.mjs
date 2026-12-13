// Browser-side checks: SVG -> polylines/raster in real headless Chrome, via the page's own code.
// Run: node laser_web/test_browser.mjs [screenshot.png]
// Needs Node 22+ and Chrome/Chromium (set CHROME=/path/to/chrome if not found). Starts its own server; no laser needed.
import { spawn } from "node:child_process";
import { writeFileSync, mkdtempSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const PORT = 8041, CDP = 9341;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const win = process.platform === "win32";
const python = process.env.PYTHON || join(here, "..", ".venv", win ? "Scripts/python.exe" : "bin/python");
const chromeBin = process.env.CHROME || [
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
].find(existsSync);
if (!chromeBin) throw new Error("Chrome not found: set CHROME=/path/to/chrome");
const server = spawn(python, [join(here, "server.py")], { env: { ...process.env, PORT: String(PORT) }, stdio: "ignore" });
const chrome = spawn(chromeBin,
  ["--headless=new", `--remote-debugging-port=${CDP}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), "k40web-"))}`, "about:blank"], { stdio: "ignore" });
const cleanup = () => { chrome.kill(); server.kill(); };

const TEST_DISC = `<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">
  <circle cx="50" cy="50" r="7.5" fill="none" stroke="#0000ff" stroke-width="0.1"/>
  <path d="M44.95,48.2 H46.95 M45.95,48.2 V51.8 M49.65,48.2 H47.65 V51.8 H49.65 M47.65,50.0 H49.25 M52.35,48.2 H50.35 V50.0 H52.35 V51.8 H50.35 M53.05,48.2 H55.05 M54.05,48.2 V51.8" fill="none" stroke="#0000ff" stroke-width="0.1"/>
</svg>`;
// 1in page in px units; 10x10mm-ish black square with a red cut outline in a transformed group.
const MIXED = `<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" onload="alert(1)">
  <script>window.__pwned = true</script>
  <g transform="translate(10,10) scale(2)">
    <rect x="0" y="0" width="20" height="20" fill="#000"/>
    <rect x="-2" y="-2" width="24" height="24" fill="none" stroke="red" stroke-width="0.5"/>
  </g>
</svg>`;

try {
  let tabs;
  for (let i = 0; i < 50 && !tabs; i++) { try { tabs = await (await fetch(`http://127.0.0.1:${CDP}/json`)).json(); } catch { await sleep(200); } }
  const ws = new WebSocket(tabs.find((t) => t.type === "page").webSocketDebuggerUrl);
  await new Promise((r) => (ws.onopen = r));
  let id = 0; const pending = new Map();
  ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && pending.has(d.id)) { pending.get(d.id)(d); pending.delete(d.id); } };
  const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text);
    return r.result.result.value;
  };
  await send("Emulation.setDeviceMetricsOverride", { width: 1400, height: 800, deviceScaleFactor: 1, mobile: false });
  for (let i = 0; i < 50; i++) { try { await fetch(`http://127.0.0.1:${PORT}/api/status`); break; } catch { await sleep(200); } }
  await send("Page.navigate", { url: `http://127.0.0.1:${PORT}/` });
  await sleep(1000);
  const load = (svg) => ev(`loadSvgText(${JSON.stringify(svg)}, "t.svg").then(() => ({bbox: design.bbox, raster: design.hasRaster, cut: design.vectors.cut, engrave: design.vectors.engrave}))`);
  const near = (a, b, msg) => assert.ok(Math.abs(a - b) < 0.01, `${msg}: ${a} vs ${b}`);

  // 1. Blue strokes -> engrave polylines with exact subpath ends, nothing else.
  let d = await load(TEST_DISC);
  assert.equal(d.raster, false, "test disc has no raster content");
  assert.equal(d.cut.length, 0);
  assert.equal(d.engrave.length, 8, "circle + 7 letter strokes");
  near(d.bbox.x, 42.5, "bbox x"); near(d.bbox.y, 42.5, "bbox y"); near(d.bbox.w, 15, "bbox w"); near(d.bbox.h, 15, "bbox h");
  const circle = d.engrave[0];
  assert.ok(circle.length > 30, "circle keeps its shape after simplification");
  near(circle[0][0], circle.at(-1)[0], "circle closed x"); near(circle[0][1], circle.at(-1)[1], "circle closed y");
  const starts = [[44.95, 48.2], [45.95, 48.2], [49.65, 48.2], [47.65, 50], [52.35, 48.2], [53.05, 48.2], [54.05, 48.2]];
  const ends = [[46.95, 48.2], [45.95, 51.8], [49.65, 51.8], [49.25, 50], [50.35, 51.8], [55.05, 48.2], [54.05, 51.8]];
  d.engrave.slice(1).forEach((pl, i) => {
    near(pl[0][0], starts[i][0], `stroke ${i} start x`); near(pl[0][1], starts[i][1], `stroke ${i} start y`);
    near(pl.at(-1)[0], ends[i][0], `stroke ${i} end x`); near(pl.at(-1)[1], ends[i][1], `stroke ${i} end y`);
  });

  // 2. Fill -> raster, red stroke -> cut, transforms honoured, scripts stripped.
  d = await load(MIXED);
  assert.equal(await ev("!!window.__pwned"), false, "SVG scripts must not run");
  assert.equal(d.raster, true);
  assert.equal(d.cut.length, 1);
  const px = 25.4 / 96; // user unit = 1px
  near(d.bbox.x, 6 * px, "mixed bbox x (cut outline at 10-4px)"); near(d.bbox.w, 48 * px, "mixed bbox w");
  const job = await ev(`buildJob().then(j => ({w: j.width, h: j.height, dpi: j.raster && j.raster.dpi, png: !!(j.raster && j.raster.png), cut: j.cut && j.cut.polylines.length, first: j.cut && j.cut.polylines[0][0]}))`);
  near(job.w, 48 * px, "job width"); near(job.dpi, 1000, "raster dpi");
  assert.ok(job.png, "raster png sent"); assert.equal(job.cut, 1);
  near(job.first[0], 0, "cut starts at design left edge"); near(job.first[1], 0, "cut starts at design top edge");
  near(await ev(`(design.scale = 0.5, buildJob().then(j => j.raster.dpi))`), 1000, "raster dpi at half scale");

  // 2b. Path parser: per-segment paths trace the same geometry as the browser's own path.
  const segCheck = await ev(`(() => {
    const d = "m10 10 h5 v5 l-2,3 c1 1 2 2 3 0 s4-4 5 0 q2 3 4 0 t4 0 a3 2 30 016 0 z m5 5 1e1 0 L40 40 40 50 Z M60 60 C70 60 70 70 60 70 S50 80 60 80 Q70 90 80 80 T100 80 A5 5 0 1 1 90 80";
    const mk = (s) => { const p = document.createElementNS("http://www.w3.org/2000/svg", "path"); p.setAttribute("d", s); document.querySelector("svg").appendChild(p); const L = p.getTotalLength(); p.remove(); return L; };
    const runs = pathSegments(d);
    return { runs: runs.map((r) => r.length), whole: mk(d), parts: runs.flat().reduce((a, s) => a + mk(s), 0) };
  })()`);
  assert.deepEqual(segCheck.runs, [9, 4, 5], "one run per subpath, every segment kept");
  assert.ok(Math.abs(segCheck.whole - segCheck.parts) < 0.01, `segments trace the path: ${segCheck.whole} vs ${segCheck.parts}`);

  // 3. Center on laser head: design center follows the head, survives resize, unticks on manual move.
  await load(TEST_DISC);
  const follow = await ev(`(() => {
    applyStatus({ ...status, connected: true, busy: false, pos: [100, 80] });
    const cb = document.querySelector("#follow-head"); cb.checked = true; cb.dispatchEvent(new Event("change"));
    const a = { x: design.x, y: design.y };
    applyStatus({ ...status, pos: [120.5, 60] });
    const b = { x: design.x, y: design.y };
    const w = document.querySelector("#in-w"); w.value = "30"; w.dispatchEvent(new Event("change"));
    const c = { x: design.x, y: design.y, w: designSize().w };
    const ax = document.querySelector("#in-aim-x"); ax.value = "10"; ax.dispatchEvent(new Event("change"));
    const d = { x: design.x, y: design.y };
    ax.value = "0"; ax.dispatchEvent(new Event("change"));
    document.querySelector("#btn-center").click();
    return { a, b, c, d, after: cb.checked };
  })()`);
  near(follow.a.x, 92.5, "centered x"); near(follow.a.y, 72.5, "centered y");
  near(follow.b.x, 113, "follows jog x"); near(follow.b.y, 52.5, "follows jog y");
  near(follow.c.w, 30, "resized"); near(follow.c.x, 105.5, "stays centered after resize");
  near(follow.d.x, 115.5, "aim offset shifts the design right"); near(follow.d.y, 45, "aim offset leaves y alone");
  assert.equal(follow.after, false, "Center on bed stops following");

  if (process.argv[2]) {
    await load(TEST_DISC);
    const shot = await send("Page.captureScreenshot", { format: "png" });
    writeFileSync(process.argv[2], Buffer.from(shot.result.data, "base64"));
  }
  ws.close();
  console.log("browser tests: all passed");
} finally { cleanup(); }

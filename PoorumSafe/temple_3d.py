"""3D viewer for the temple crowd simulation.

JuPedSim integrates pedestrians in 2-D (that is what pedestrian-dynamics models are validated for),
so the "3D simulation" is a 3-D digital-twin render of the very same trajectories: extruded walls,
roofed sanctum, gateway, people, volunteers, risk beacons, queue markings and the volunteer-alert
feed - all driven by the recording written by temple_crowd_sim.py (out/recording.json).

    python temple_3d.py out/recording.json out/temple_3d.html      # rebuild the viewer from a recording
"""
from __future__ import annotations

import json
import pathlib
import sys

THREE_CDN = "https://cdn.jsdelivr.net/npm/three@0.149.0/build/three.min.js"


def _three_tag():
    here = pathlib.Path(__file__).resolve().parent
    for p in (here / "three.min.js", here / "vendor" / "three.min.js",
              here / "vendor" / "node_modules" / "three" / "build" / "three.min.js"):
        if p.exists():
            return "<script>" + p.read_text(encoding="utf-8") + "</script>"   # fully offline
    return f'<script src="{THREE_CDN}"></script>'


def _render(recording: dict, live: bool, session: int, three_tag: str | None):
    data = json.dumps(recording, separators=(",", ":"))
    return (TEMPLATE.replace("__THREE__", three_tag if three_tag is not None else _three_tag())
                    .replace("__LIVE__", "true" if live else "false")
                    .replace("__SESSION__", str(int(session)))
                    .replace("__DATA__", data))


def build_html(recording: dict, out_path, three_tag: str | None = None):
    """Static replay viewer (written to output/temple_3d.html after a run)."""
    pathlib.Path(out_path).write_text(_render(recording, False, 0, three_tag), encoding="utf-8")
    return out_path


def live_html(meta: dict, session: int, three_tag: str | None = None) -> str:
    """Live viewer served by volunteer_server.py at /3d - frames arrive by polling /api/poll."""
    return _render({"meta": meta, "frames": [], "feed": []}, True, session, three_tag)


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>Temple crowd digital twin - 3D</title>
<style>
 html,body{margin:0;height:100%;overflow:hidden;background:#bfd9ec;font:13px/1.35 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#eef}
 #c{position:fixed;inset:0}
 .panel{position:fixed;background:rgba(14,20,32,.78);backdrop-filter:blur(6px);border-radius:10px;padding:10px 12px;box-shadow:0 2px 14px rgba(0,0,0,.35)}
 #hud{left:10px;top:10px;min-width:250px}
 #hud h1{margin:0 0 6px;font-size:14px;letter-spacing:.3px}
 #hud .big{font-size:22px;font-weight:700}
 #hud .row{display:flex;justify-content:space-between;gap:12px}
 .chip{margin-top:5px;padding:4px 8px;border-radius:6px;border-left:6px solid #2e9e44;background:rgba(255,255,255,.08);font-size:12px}
 #feed{right:10px;top:10px;width:330px;max-height:46vh;overflow:hidden}
 #feed h2{margin:0 0 6px;font-size:13px}
 .msg{padding:4px 6px;margin-bottom:4px;border-radius:5px;border-left:4px solid #888;background:rgba(255,255,255,.07);font-size:12px}
 .msg b{opacity:.7;font-weight:600;margin-right:4px}
 #bar{left:50%;transform:translateX(-50%);bottom:10px;width:min(920px,calc(100vw - 20px));box-sizing:border-box}
 #bar .line{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
 button,select{background:#26334d;color:#eef;border:1px solid #3d4d70;border-radius:6px;padding:5px 9px;font:inherit;cursor:pointer}
 button:hover{background:#31416a} button.on{background:#3b6fd8;border-color:#6d97f0}
 #seek{flex:1;min-width:140px;accent-color:#6d97f0}
 #ticks{position:relative;height:8px;margin:2px 0 6px}
 #ticks i{position:absolute;top:0;width:3px;height:8px;border-radius:2px}
 #banner{position:fixed;left:50%;top:18%;transform:translateX(-50%);padding:12px 22px;border-radius:12px;font-size:20px;font-weight:700;color:#fff;
   display:none;box-shadow:0 4px 22px rgba(0,0,0,.5);text-align:center;max-width:80vw}
 .lg{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px;vertical-align:middle}
 @media(max-width:700px){#feed{width:56vw;max-height:30vh}#hud{min-width:0}}
</style></head><body>
<div id="c"></div>
<div id="banner"></div>
<div id="hud" class="panel">
 <h1>Temple crowd digital twin &mdash; 3D</h1>
 <div class="row"><span class="big" id="tm">t = 0 s</span><span id="mode"></span></div>
 <div class="row"><span>Inside: <b id="inside">0</b></span><span>In line: <b id="queued">0</b></span><span>Outside gate: <b id="backlog">0</b></span></div>
 <div id="zones"></div>
 <div style="margin-top:6px;font-size:11px;opacity:.85">
  <span class="lg" style="background:#5b8bd6"></span>moving
  <span class="lg" style="background:#ff9f1c"></span>held in line
  <span class="lg" style="background:#9be000"></span>volunteer</div>
</div>
<div id="feed" class="panel"><h2>Volunteer app &mdash; live alerts</h2><div id="msgs"></div></div>
<div id="bar" class="panel">
 <div id="ticks"></div>
 <div class="line">
  <button id="play">Pause</button>
  <input id="seek" type="range" min="0" max="1000" value="0">
  <select id="spd"><option value="1">1x</option><option value="2">2x</option><option value="4" selected>4x</option><option value="8">8x</option><option value="16">16x</option></select>
  <button data-cam="over" class="on">Overview</button><button data-cam="top">Top</button><button data-cam="pass">Passage</button><button data-cam="eye">Pilgrim view</button>
  <button id="nat">Natural colours</button><button id="roof" class="on">Roof</button>
 </div>
</div>
__THREE__
<script>
"use strict";
const REC = __DATA__;
const META = REC.meta, FR = REC.frames || [], FEED = REC.feed || [];
const LV = META.levels, LC = META.level_colours;
let END = FR.length ? FR[FR.length - 1].t : 1;
const LIVE = __LIVE__, SESSION = __SESSION__;
const $ = id => document.getElementById(id);

// ------------------------------------------------------------------ renderer / scene
const renderer = new THREE.WebGLRenderer({antialias: true});
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.shadowMap.enabled = true;
$('c').appendChild(renderer.domElement);
const scene = new THREE.Scene();
scene.background = new THREE.Color(0xbfd9ec);
scene.fog = new THREE.Fog(0xbfd9ec, 110, 260);
const camera = new THREE.PerspectiveCamera(50, 1, 0.1, 600);
const P = (x, y, h) => new THREE.Vector3(x, h || 0, -y);        // sim (x,y) -> three (x, up, -y)

scene.add(new THREE.HemisphereLight(0xffffff, 0x8d9275, 0.85));
const sun = new THREE.DirectionalLight(0xfff1d6, 0.9);
sun.position.set(34, 60, 30); sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
Object.assign(sun.shadow.camera, {left: -50, right: 50, top: 50, bottom: -50, near: 1, far: 160});
sun.target.position.set(26, 0, -10);
scene.add(sun, sun.target);

const ground = new THREE.Mesh(new THREE.PlaneGeometry(500, 500), new THREE.MeshStandardMaterial({color: 0xaebf92, roughness: 1}));
ground.rotation.x = -Math.PI / 2; ground.position.y = -0.03; ground.receiveShadow = true; scene.add(ground);

const matWall = new THREE.MeshStandardMaterial({color: 0xcdbb97, roughness: .9});
const matStone = new THREE.MeshStandardMaterial({color: 0xe7dcc2, roughness: .95});
function box(w, h, d, mat, x, y, z, ry) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat);
  m.position.set(x, y, z); if (ry) m.rotation.y = ry; m.castShadow = true; m.receiveShadow = true; scene.add(m); return m;
}

// floor + walls from the simulation geometry
META.polygons.forEach(poly => {
  const sh = new THREE.Shape(poly.map(p => new THREE.Vector2(p[0], p[1])));
  const f = new THREE.Mesh(new THREE.ShapeGeometry(sh), matStone);
  f.rotation.x = -Math.PI / 2; f.receiveShadow = true; scene.add(f);
  for (let i = 0; i < poly.length - 1; i++) {
    const [x0, y0] = poly[i], [x1, y1] = poly[i + 1];
    const L = Math.hypot(x1 - x0, y1 - y0); if (L < 0.01) continue;
    const mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
    if (mx < 0.5 && Math.abs(x0 - x1) < 0.01) continue;          // open gate side
    const H = mx < 30 ? 2.2 : mx < 42 ? 3.6 : 4.6;
    box(L, H, 0.4, matWall, mx, H / 2, -my, Math.atan2(y1 - y0, x1 - x0));
  }
});

// gateway (gopuram-style) at the passage entrance
const matGold = new THREE.MeshStandardMaterial({color: 0xd4a017, metalness: .5, roughness: .4});
const matRed = new THREE.MeshStandardMaterial({color: 0xa3402a, roughness: .8});
[8.5, 11.5].forEach(y => box(0.9, 4.6, 0.9, matWall, 30, 2.3, -y));
box(1.2, 0.8, 4.4, matRed, 30, 5.0, -10);
box(1.0, 0.8, 3.2, matGold, 30, 5.8, -10);
box(0.8, 0.8, 2.0, matRed, 30, 6.6, -10);
// sanctum roof
const roofMat = new THREE.MeshStandardMaterial({color: 0xb5651d, roughness: .8, transparent: true, opacity: .72});
const roofGeo = new THREE.ConeGeometry(Math.SQRT2, 1, 4); roofGeo.rotateY(Math.PI / 4);
const roof = new THREE.Mesh(roofGeo, roofMat);
roof.scale.set(5.6, 4.2, 6.7); roof.position.set(47, 4.6 + 2.1, -10); roof.castShadow = true; scene.add(roof);
const finial = new THREE.Mesh(new THREE.SphereGeometry(0.35, 12, 10), matGold); finial.position.set(47, 11.2, -10); scene.add(finial);
box(1.2, 1.0, 1.2, matGold, 50.6, 0.5, -10);                      // idol pedestal

// zone floor overlays + beacons + labels
function label(text, bg, w, h) {
  const c = document.createElement('canvas'); c.width = 320; c.height = 80;
  const g = c.getContext && c.getContext('2d');
  const sp = new THREE.Sprite(new THREE.SpriteMaterial({map: g ? new THREE.CanvasTexture(c) : null, transparent: true, depthWrite: false}));
  sp.scale.set(w || 5, h || 1.25, 1);
  sp.userData.draw = (t, col) => {
    if (!g) return; g.clearRect(0, 0, 320, 80); g.fillStyle = col || bg || 'rgba(20,28,45,.85)';
    g.beginPath(); g.roundRect ? g.roundRect(4, 8, 312, 64, 14) : g.rect(4, 8, 312, 64); g.fill();
    g.fillStyle = '#fff'; g.font = 'bold 30px system-ui,Arial'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(t, 160, 41);
    sp.material.map.needsUpdate = true;
  };
  sp.userData.draw(text, bg); return sp;
}
const zoneMesh = [], beacon = [];
META.zones.forEach((z, i) => {
  const w = z.x1 - z.x0, h = z.y1 - z.y0;
  const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({color: 0x2e9e44, transparent: true, opacity: .16, depthWrite: false}));
  m.rotation.x = -Math.PI / 2; m.position.set((z.x0 + z.x1) / 2, 0.05, -(z.y0 + z.y1) / 2); scene.add(m); zoneMesh.push(m);
  const b = new THREE.Mesh(new THREE.CylinderGeometry(.45, .45, 7, 12), new THREE.MeshBasicMaterial({color: 0xe03a2f, transparent: true, opacity: 0}));
  b.position.set((z.x0 + z.x1) / 2, 3.5, -(z.y0 + z.y1) / 2); scene.add(b); beacon.push(b);
  const lb = label(z.name, 'rgba(20,28,45,.8)', 5.2, 1.3); lb.position.set((z.x0 + z.x1) / 2, 7.6 + i * .2, -(z.y0 + z.y1) / 2); scene.add(lb);
});
const lbGate = label('GATE', 'rgba(20,28,45,.8)', 4, 1); lbGate.position.set(0.5, 3.4, -10); scene.add(lbGate);
const lbSanct = label('SANCTUM', 'rgba(120,70,10,.9)', 5, 1.2); lbSanct.position.set(47, 12.4, -10); scene.add(lbSanct);
const gateSign = label('ENTRY: OPEN', 'rgba(46,158,68,.95)', 5.2, 1.3); gateSign.position.set(1.0, 2.2, -10); scene.add(gateSign);
let gateTxt = '';

// floor markings of the volunteer-formed lines / dispersal grid
const laneGroups = {};
Object.keys(META.layouts).forEach(name => {
  const L = META.layouts[name], g = new THREE.Group(); g.visible = false;
  const len = L.cap * L.sp + 0.6;
  L.ys.forEach(y => {
    const s = new THREE.Mesh(new THREE.PlaneGeometry(len, 0.12), new THREE.MeshBasicMaterial({color: name === 'LINES' ? 0xffd54a : 0x7fb6ff, transparent: true, opacity: .85}));
    s.rotation.x = -Math.PI / 2; s.position.set(L.x_front + 0.5 - len / 2, 0.07, -y); g.add(s);
  });
  scene.add(g); laneGroups[name] = g;
});

// ------------------------------------------------------------------ people (instanced) + volunteers
const MAXN = 1100;
const body = new THREE.InstancedMesh(new THREE.CylinderGeometry(.2, .23, 1.1, 8).translate(0, .55, 0), new THREE.MeshStandardMaterial({roughness: .8}), MAXN);
const head = new THREE.InstancedMesh(new THREE.SphereGeometry(.14, 8, 6).translate(0, 1.27, 0), new THREE.MeshStandardMaterial({roughness: .9}), MAXN);
body.castShadow = head.castShadow = true; body.frustumCulled = head.frustumCulled = false;
const dummy = new THREE.Object3D(), tmpC = new THREE.Color();
const CLOTH = ['#c0392b', '#2980b9', '#8e44ad', '#d68910', '#16a085', '#7f8c8d', '#f1c40f', '#ecf0f1', '#27ae60', '#e67e22'];
const SKIN = ['#8d5524', '#a1683a', '#c68642', '#6f4518'];
const hash = n => { n = (n * 2654435761) >>> 0; return n; };
for (let i = 0; i < MAXN; i++) { body.setColorAt(i, tmpC.set('#888')); head.setColorAt(i, tmpC.set(SKIN[i % 4])); }
body.count = head.count = 0; scene.add(body, head);
let natural = false;

const volMesh = {};
function makeVol(name) {
  const g = new THREE.Group();
  const b = new THREE.Mesh(new THREE.CylinderGeometry(.24, .27, 1.15, 10).translate(0, .58, 0), new THREE.MeshStandardMaterial({color: 0xa6ff00, emissive: 0x335500}));
  const h = new THREE.Mesh(new THREE.SphereGeometry(.17, 10, 8).translate(0, 1.32, 0), new THREE.MeshStandardMaterial({color: 0xffcc00}));
  const mk = new THREE.Mesh(new THREE.ConeGeometry(.28, .6, 10).rotateX(Math.PI), new THREE.MeshBasicMaterial({color: 0x00b3ff}));
  mk.position.y = 2.6; mk.name = 'mk';
  const ring = new THREE.Mesh(new THREE.RingGeometry(.55, .75, 24).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({color: 0x999999, side: THREE.DoubleSide}));
  ring.position.y = .06; ring.name = 'ring';
  const lb = label(name, 'rgba(10,60,20,.9)', 3.6, .9); lb.position.y = 3.5; lb.name = 'lb';
  b.castShadow = h.castShadow = true; g.add(b, h, mk, ring, lb); g.visible = false; scene.add(g); g.userData.txt = name; return g;
}
const STATUS_COL = {EN_ROUTE: 0xffb000, ON_SCENE: 0x2ecc71, MAINTAIN: 0x2ecc71, STANDBY: 0x999999, RETURNING: 0x999999};

// ------------------------------------------------------------------ frame lookup + interpolation
function idxAt(t) {
  let lo = 0, hi = FR.length - 1;
  while (lo < hi) { const m = (lo + hi + 1) >> 1; if (FR[m].t <= t) lo = m; else hi = m - 1; }
  return lo;
}
function amap(f) {
  if (!f._m) { const m = new Map(); const a = f.agents; for (let j = 0; j < a.length; j += 4) m.set(a[j], j); f._m = m; }
  return f._m;
}
const heading = new Map();
function updateAgents(t) {
  if (!FR.length) return;
  const i = idxAt(t), f = FR[i], g = FR[Math.min(i + 1, FR.length - 1)];
  const u = g.t > f.t ? Math.min(Math.max((t - f.t) / (g.t - f.t), 0), 1) : 0;
  const gm = amap(g), a = f.agents; let n = 0;
  for (let j = 0; j < a.length && n < MAXN; j += 4, n++) {
    const id = a[j]; let x = a[j + 1] / 10, y = a[j + 2] / 10;
    const k = gm.get(id);
    if (k !== undefined) { x += (g.agents[k + 1] / 10 - x) * u; y += (g.agents[k + 2] / 10 - y) * u; }
    const hs = hash(id), sc = .9 + (hs % 21) / 100;
    dummy.position.set(x, 0, -y); dummy.scale.set(1, sc, 1); dummy.rotation.y = 0; dummy.updateMatrix();
    body.setMatrixAt(n, dummy.matrix); head.setMatrixAt(n, dummy.matrix);
    const q = a[j + 3] === 1;
    if (natural) tmpC.set(CLOTH[hs % CLOTH.length]); else tmpC.set(q ? '#ff9f1c' : '#5b8bd6');
    body.setColorAt(n, tmpC);
  }
  body.count = head.count = n;
  body.instanceMatrix.needsUpdate = head.instanceMatrix.needsUpdate = true;
  if (body.instanceColor) body.instanceColor.needsUpdate = true;
}
function updateVols(t, now) {
  if (!FR.length) return;
  const i = idxAt(t), f = FR[i], g = FR[Math.min(i + 1, FR.length - 1)];
  const u = g.t > f.t ? Math.min(Math.max((t - f.t) / (g.t - f.t), 0), 1) : 0;
  const gv = {}; g.vols.forEach(v => gv[v[0]] = v);
  f.vols.forEach(v => {
    const m = volMesh[v[0]] || (volMesh[v[0]] = makeVol(v[0]));
    let x = v[1], y = v[2]; const w = gv[v[0]];
    if (w) { x += (w[1] - x) * u; y += (w[2] - y) * u; }
    m.visible = true; m.position.set(x, 0, -y);
    m.getObjectByName('mk').position.y = 2.6 + 0.15 * Math.sin(now * 4);
    m.getObjectByName('ring').material.color.setHex(STATUS_COL[v[3]] || 0x999999);
    const txt = v[0] + (v[3] === 'STANDBY' ? ' standby' : ' ' + v[4]);
    const lb = m.getObjectByName('lb');
    if (m.userData.txt !== txt) { m.userData.txt = txt; lb.userData.draw(txt, v[3] === 'STANDBY' ? 'rgba(70,70,70,.9)' : 'rgba(10,90,30,.92)'); }
  });
}
const RC = LC.map(c => new THREE.Color(c));
function updateZones(t, now) {
  if (!FR.length) return;
  const f = FR[idxAt(t)];
  f.zones.forEach((z, i) => {
    const r = z[0]; zoneMesh[i].material.color.copy(RC[r]); zoneMesh[i].material.opacity = r ? .42 : .14;
    beacon[i].material.color.copy(RC[r]); beacon[i].material.opacity = r >= 2 ? .25 + .2 * Math.sin(now * 6) : 0;
  });
  Object.keys(laneGroups).forEach(k => laneGroups[k].visible = (f.order === k));
  const gt = f.gate === 'ORDERED' ? 'ENTRY: METERED' : 'ENTRY: OPEN';
  if (gt !== gateTxt) { gateTxt = gt; gateSign.userData.draw(gt, f.gate === 'ORDERED' ? 'rgba(200,120,0,.95)' : 'rgba(46,158,68,.95)'); }
  $('tm').textContent = 't = ' + f.t.toFixed(0) + ' s';
  $('mode').textContent = 'order: ' + f.order;
  $('inside').textContent = f.inside; $('queued').textContent = f.queued; $('backlog').textContent = f.backlog;
  $('zones').innerHTML = f.zones.map((z, i) => '<div class="chip" style="border-color:' + LC[z[0]] + '"><b>' + META.zones[i].name + '</b>: ' +
     LV[z[0]] + ' &middot; ' + z[2] + ' ppl &middot; ' + z[1].toFixed(1) + '/m&sup2; &middot; HI ' + z[4].toFixed(0) + '&deg;C &middot; ' + z[5].toLowerCase() + '</div>').join('');
}

// ------------------------------------------------------------------ volunteer-app feed
const KC = {ALERT: '#e03a2f', ESCALATION: '#7a0f6b', AUDIO: '#7a0f6b', DISPATCH: '#1f77b4', ON_SCENE: '#1f77b4', ACTION: '#2e9e44',
            UPDATE: '#888', RESOLVED: '#2e9e44', STAND_DOWN: '#2e9e44'};
let lastFeedN = -1, bannerUntil = 0;
function updateFeed(t, now) {
  let n = 0; while (n < FEED.length && FEED[n].t <= t) n++;
  if (n !== lastFeedN) {
    if (n > lastFeedN && lastFeedN >= 0 && n - lastFeedN <= 3) {
      const m = FEED[n - 1];
      if (m.kind === 'ALERT' || m.kind === 'ESCALATION' || m.kind === 'RESOLVED' || m.kind === 'ACTION') {
        const b = $('banner'); b.textContent = (m.kind === 'RESOLVED' ? 'RESOLVED: ' : m.kind === 'ACTION' ? 'VOLUNTEERS: ' : '') + m.title;
        b.style.background = KC[m.kind]; b.style.display = 'block'; bannerUntil = now + 3.5;
      }
    }
    lastFeedN = n;
    $('msgs').innerHTML = FEED.slice(Math.max(0, n - 7), n).reverse().filter(m => m.kind !== 'UPDATE' || true).map(m =>
      '<div class="msg" style="border-color:' + (KC[m.kind] || '#888') + '"><b>' + m.t.toFixed(0) + 's ' + m.kind + '</b>' + m.title + '</div>').join('');
  }
  if (bannerUntil && now > bannerUntil) { $('banner').style.display = 'none'; bannerUntil = 0; }
}

// ------------------------------------------------------------------ orbit camera (no external deps)
const CAMS = {
  over: {tx: 28, ty: 0, tz: -10, r: 78, th: 0.25, ph: 0.95},
  top:  {tx: 27, ty: 0, tz: -10, r: 80, th: 0.0, ph: 0.06},
  pass: {tx: 33, ty: 1, tz: -10, r: 26, th: 0.7, ph: 1.0},
  eye:  {tx: 22, ty: 1.3, tz: -10, r: 16, th: -Math.PI / 2, ph: 1.46}
};
const cur = Object.assign({}, CAMS.over), goal = Object.assign({}, CAMS.over);
function applyCam() {
  const s = Math.sin(cur.ph);
  camera.position.set(cur.tx + cur.r * s * Math.sin(cur.th), cur.ty + cur.r * Math.cos(cur.ph), cur.tz + cur.r * s * Math.cos(cur.th));
  camera.lookAt(cur.tx, cur.ty, cur.tz);
}
function stepCam() { for (const k in goal) cur[k] += (goal[k] - cur[k]) * 0.12; applyCam(); }
document.querySelectorAll('[data-cam]').forEach(b => b.onclick = () => {
  Object.assign(goal, CAMS[b.dataset.cam]);
  document.querySelectorAll('[data-cam]').forEach(x => x.classList.toggle('on', x === b));
});
const dom = renderer.domElement, ptrs = new Map(); let pinch = 0;
dom.addEventListener('contextmenu', e => e.preventDefault());
dom.addEventListener('pointerdown', e => { ptrs.set(e.pointerId, e); dom.setPointerCapture && dom.setPointerCapture(e.pointerId); });
dom.addEventListener('pointerup', e => { ptrs.delete(e.pointerId); pinch = 0; });
dom.addEventListener('pointercancel', e => { ptrs.delete(e.pointerId); pinch = 0; });
dom.addEventListener('pointermove', e => {
  const prev = ptrs.get(e.pointerId); if (!prev) return;
  const dx = e.clientX - prev.clientX, dy = e.clientY - prev.clientY; ptrs.set(e.pointerId, e);
  if (ptrs.size === 2) {
    const [a, b] = [...ptrs.values()], d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
    if (pinch) goal.r = Math.min(160, Math.max(5, goal.r * pinch / d)); pinch = d; return;
  }
  if (e.buttons === 2 || e.shiftKey) {                                  // pan on the ground plane
    const k = goal.r * 0.0016, st = Math.sin(goal.th), ct = Math.cos(goal.th);
    goal.tx += (-dx * ct + dy * st) * k; goal.tz += (dx * st + dy * ct) * k;
  } else {
    goal.th -= dx * 0.006; goal.ph = Math.min(1.52, Math.max(0.05, goal.ph - dy * 0.006));
  }
});
dom.addEventListener('wheel', e => { e.preventDefault(); goal.r = Math.min(160, Math.max(5, goal.r * (1 + Math.sign(e.deltaY) * 0.1))); }, {passive: false});

// ------------------------------------------------------------------ controls + loop
let simT = 0, playing = true, speed = 4, seeking = false;
$('play').onclick = () => { if (simT >= END) simT = 0; playing = !playing; $('play').textContent = playing ? 'Pause' : 'Play'; };
$('spd').onchange = e => speed = +e.target.value;
$('nat').onclick = e => { natural = !natural; e.target.classList.toggle('on', natural); };
$('roof').onclick = e => { roof.visible = !roof.visible; e.target.classList.toggle('on', roof.visible); };
$('seek').oninput = e => { simT = (+e.target.value / 1000) * END; lastFeedN = -1; };
FEED.forEach(m => {
  if (!['ALERT', 'RESOLVED', 'ACTION'].includes(m.kind)) return;
  const i = document.createElement('i'); i.style.left = (m.t / END * 100) + '%'; i.style.background = KC[m.kind]; i.title = m.title; $('ticks').appendChild(i);
});
function resize() {
  const w = Math.max(window.innerWidth, 1), h = Math.max(window.innerHeight, 1);
  renderer.setSize(w, h); camera.aspect = w / h; camera.updateProjectionMatrix();
}
window.addEventListener('resize', resize); resize();
// ------------------------------------------------------------------ LIVE mode (served by volunteer_server.py at /3d)
let liveSeq = 0, liveFt = -1, liveBuf = 1.0, lastOk = 0;
if (LIVE) {
  ['play', 'seek', 'spd', 'ticks'].forEach(id => $(id).style.display = 'none');
  document.querySelector('#hud h1').innerHTML += ' <span id="livebadge" style="color:#ff5252;font-size:12px">&#9679; LIVE</span>';
  setInterval(async () => {
    try {
      const r = await fetch('/api/poll?since=' + liveSeq + '&session=' + SESSION + '&ft=' + liveFt, {cache: 'no-store'});
      const d = await r.json();
      if (d.session !== SESSION) { location.reload(); return; }         // simulation restarted
      liveSeq = d.seq; lastOk = performance.now();
      d.feed.forEach(m => FEED.push(m));
      (d.frames || []).forEach(f => {
        if (FR.length && f.t < FR[FR.length - 1].t - 1) { location.reload(); return; }
        if (!FR.length || f.t > FR[FR.length - 1].t) { FR.push(f); END = f.t; liveFt = f.t; }
      });
    } catch (e) { /* server not reachable - keep last picture */ }
  }, 400);
}
function liveClock(dt) {
  if (FR.length < 2) { $('tm').textContent = 'waiting for simulation data...'; return; }
  const target = END - liveBuf;                       // render slightly behind the newest frame -> smooth interpolation
  if (simT === 0 || Math.abs(target - simT) > 15) simT = target;
  else simT += (target - simT) * Math.min(1, dt * 4.0);
  while (FR.length > 40 && FR[1].t < simT - 5) FR.shift();      // keep memory bounded on long runs
  const b = $('livebadge'); if (b) { const ok = performance.now() - lastOk < 3000; b.innerHTML = ok ? '&#9679; LIVE' : '&#9679; CONNECTION LOST'; b.style.color = ok ? '#ff5252' : '#ffb000'; }
}
let last = performance.now();
function frame(nowMs) {
  const dt = Math.min((nowMs - last) / 1000, .1); last = nowMs; const now = nowMs / 1000;
  if (LIVE) liveClock(dt);
  else if (playing) { simT += dt * speed; if (simT >= END) { simT = END; playing = false; $('play').textContent = 'Replay'; } }
  $('seek').value = Math.round(simT / END * 1000);
  if (!LIVE || FR.length > 1) { updateAgents(simT); updateVols(simT, now); updateZones(simT, now); updateFeed(simT, now); }
  stepCam(); renderer.render(scene, camera);
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
</script></body></html>
"""

if __name__ == "__main__":
    src = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "output/recording.json")
    dst = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else src.with_name("temple_3d.html"))
    build_html(json.loads(src.read_text()), dst)
    print("written", dst)

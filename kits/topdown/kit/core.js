/* ============================================================
   FORGE top-down kit - core.js
   The namespace, small helpers, and the content registry.
   Plain <script>, no modules: runs from file://.
   ============================================================ */
"use strict";

var Forge = window.Forge = window.Forge || {};
Forge.version = 'forge-topdown 0.1';
Forge.VW = 960;            // logical view size; the canvas is scaled with CSS only
Forge.VH = 540;
Forge.TILE = 30;           // tile size in px: a room is 32 x 18 tiles = exactly one 960x540 screen
Forge.GW = 32;             // room grid width in tiles
Forge.GH = 18;             // room grid height in tiles

// A game fills these in (content/config.js, art.js, enemies.js, rooms.js, boss.js, upgrades.js).
Forge.content = Forge.content || { config: {}, art: {}, enemies: {}, rooms: [], floors: [], boss: null, upgrades: [] };

// Runtime errors the game caught. Should stay empty. Also mirrored in window.__game.errors.
Forge.errors = [];
Forge.err = function (msg) {
  if (Forge.errors.length < 60) Forge.errors.push(String(msg));
};

// ---------------------------------------------------------------- helpers (also global, content may use them)
function num(v, d) { return (typeof v === 'number' && isFinite(v)) ? v : (d === undefined ? 0 : d); }
function dist2(ax, ay, bx, by) { var dx = ax - bx, dy = ay - by; return dx * dx + dy * dy; }
function dist(ax, ay, bx, by) { return Math.sqrt(dist2(ax, ay, bx, by)); }
// clamp repairs a value that is not a number but reports it first (rule 1): a silent repair hid a NaN enemy that got stuck at the edge.
function clamp(v, a, b) {
  if (typeof v !== 'number' || !isFinite(v)) { Forge.err('a value that should be a number was ' + v + ' (clamped to ' + a + ')'); v = a; }
  return v < a ? a : (v > b ? b : v);
}
function lerp(a, b, t) { return a + (b - a) * t; }
function approach(v, target, step) {
  if (v < target) return Math.min(v + step, target);
  return Math.max(v - step, target);
}
function sign(v) { return v < 0 ? -1 : (v > 0 ? 1 : 0); }
// Random helpers never return NaN, even if called with a missing argument (rule 1).
function rnd(a, b) { a = num(a, 0); b = num(b, 1); return a + Math.random() * (b - a); }
function rndi(a, b) { a = num(a, 0); b = num(b, 1); return Math.floor(a + Math.random() * (b - a + 1)); }
function pick(arr) { return (arr && arr.length) ? arr[Math.floor(Math.random() * arr.length)] : undefined; }

// deterministic RNG (mulberry32)
function makeRNG(seed) {
  var s = num(seed, 1) >>> 0;
  var f = function () {
    s = (s + 0x6D2B79F5) | 0;
    var t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  f.range = function (a, b) { return a + f() * (b - a); };
  f.int = function (a, b) { return Math.floor(a + f() * (b - a + 1)); };
  f.pick = function (arr) { return arr[Math.floor(f() * arr.length)]; };
  f.chance = function (p) { return f() < p; };
  return f;
}

// deterministic hashes -> 0..1
function hash2(x, y) { var h = Math.sin(x * 127.1 + y * 311.7) * 43758.5453; return h - Math.floor(h); }
function hash1(x) { var h = Math.sin(x * 91.7 + 13.13) * 24634.6345; return h - Math.floor(h); }

function aabb(a, b) {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
}

function offscreen(w, h) {
  var c = document.createElement('canvas');
  c.width = Math.max(1, Math.ceil(w)); c.height = Math.max(1, Math.ceil(h));
  return { c: c, x: c.getContext('2d') };
}

// '#rrggbb' + alpha -> 'rgba(...)'
function rgba(hex, a) {
  var h = String(hex).replace('#', '');
  if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
  var n = parseInt(h, 16);
  if (!isFinite(n)) n = 0xffffff;
  return 'rgba(' + ((n >> 16) & 255) + ',' + ((n >> 8) & 255) + ',' + (n & 255) + ',' + a + ')';
}
// mix two '#rrggbb' colours, t = 0..1
function mixHex(a, b, t) {
  var pa = parseInt(String(a).replace('#', ''), 16), pb = parseInt(String(b).replace('#', ''), 16);
  if (!isFinite(pa)) pa = 0; if (!isFinite(pb)) pb = 0;
  var r = Math.round(lerp((pa >> 16) & 255, (pb >> 16) & 255, t));
  var g = Math.round(lerp((pa >> 8) & 255, (pb >> 8) & 255, t));
  var bl = Math.round(lerp(pa & 255, pb & 255, t));
  return '#' + ((1 << 24) + (r << 16) + (g << 8) + bl).toString(16).slice(1);
}

function fmtTime(s) {
  s = Math.max(0, Math.floor(num(s, 0)));
  var m = Math.floor(s / 60), r = s % 60;
  return m + ':' + (r < 10 ? '0' : '') + r;
}

// Text is drawn once, at logical resolution (rule 4). o: size, col, align, weight, spacing, shadow, blur, stroke.
function txt(ctx, s, x, y, o) {
  o = o || {};
  var cfg = Forge.content.config || {};
  ctx.save();
  ctx.font = (o.weight || '400') + ' ' + (o.size || 16) + 'px ' + (cfg.font || '"Trebuchet MS", Verdana, sans-serif');
  ctx.textAlign = o.align || 'left';
  ctx.textBaseline = o.baseline || 'alphabetic';
  try { ctx.letterSpacing = (o.spacing || 0) + 'px'; } catch (e) {}
  if (o.shadow) { ctx.shadowColor = o.shadow; ctx.shadowBlur = o.blur || 12; }
  if (o.stroke) { ctx.lineWidth = o.strokeW || 3; ctx.strokeStyle = o.stroke; ctx.strokeText(s, x, y); }
  ctx.fillStyle = o.col || '#ffffff';
  ctx.fillText(s, x, y);
  ctx.restore();
}

// The palette: content/config.js palette merged over these defaults.
Forge.PALETTE = {
  bgTop: '#101830', bgBot: '#243a5c', far: '#1a2848', mid: '#22345c', near: '#101a30',
  ground: '#3a4a66', groundLight: '#5a7096', groundDark: '#1a2236', crust: '#6fd28f',
  floor: '#262f44', floorAlt: '#2b3550', wall: '#4a5878', wallTop: '#6c7ea6', wallDark: '#1a2236',
  door: '#7dffd8', doorLocked: '#ff6b6b', bolt: '#ffe9a0', enemyBolt: '#ff7a8a',
  accent: '#7dffd8', accent2: '#ffd9a0', text: '#c8d8e4', textDim: 'rgba(160,190,205,0.6)', ink: '#fff6dd',
  title: ['#fffdf3', '#ffd9a0', '#ff9d5c'], titleGlow: 'rgba(255,170,90,0.75)',
  danger: '#ff8a9c', hazard: '#ff6b6b', player: '#ffd166', enemy: '#c0507a', boss: '#a03060',
  coin: '#ffe08a', heal: '#ff7aa8', rim: '#ffffff', bossBar: ['#ff3b6b', '#ff85b8', '#ffd166'],
  panel: 'rgba(2,6,10,0.72)', mote: '#9fc6ff'
};
Forge.pal = function (k) {
  var p = (Forge.content.config && Forge.content.config.palette) || {};
  return p[k] !== undefined ? p[k] : Forge.PALETTE[k];
};

// Game content config: Forge.cfg('key', default) reads content/config.js.
Forge.cfg = function (key, dflt) {
  var c = Forge.content.config || {};
  return c[key] === undefined ? dflt : c[key];
};

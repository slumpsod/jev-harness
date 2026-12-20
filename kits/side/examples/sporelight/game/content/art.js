/* ============================================================
   SPORELIGHT - content/art.js (the original drawing code, wrapped for the kit at the bottom)
   All art is drawn in code: procedural backdrops, terrain,
   characters, enemies, boss. No external assets.
   ============================================================ */
"use strict";

var Cam = Forge.Cam;   // the original art reads the camera by this name

// ---------------------------------------------------------------- themes
var THEMES = [
  { // 0 Greenlit Hollow
    id: 'hollow', name: 'GREENLIT HOLLOW',
    skyTop: '#04141a', skyBot: '#0a2b2c',
    far: '#0a2a2e', mid: '#0d3a3a', near: '#082024',
    rock: '#123134', rockLit: '#1d4a48', rockDark: '#071a1e',
    crust: '#3ddc97', glow: '#5ff3d0', glow2: '#a8ff9e', accent: '#ffe08a',
    fog: '#0e3b3a', mote: '#7dffd8', music: 'cave', dark: 0.0
  },
  { // 1 Dripstone Deeps
    id: 'deeps', name: 'DRIPSTONE DEEPS',
    skyTop: '#070a20', skyBot: '#161a44',
    far: '#141a44', mid: '#1b2358', near: '#0c1030',
    rock: '#1b2350', rockLit: '#2c3a78', rockDark: '#0a0e28',
    crust: '#7aa8ff', glow: '#8fb8ff', glow2: '#c58cff', accent: '#7ff0ff',
    fog: '#1a2050', mote: '#9fc6ff', music: 'deep', dark: 0.12
  },
  { // 2 The Rotgarden
    id: 'rot', name: 'THE ROTGARDEN',
    skyTop: '#1b0611', skyBot: '#3d0f22',
    far: '#3a1024', mid: '#4d1730', near: '#26091a',
    rock: '#3a1526', rockLit: '#5b2338', rockDark: '#1c0713',
    crust: '#ff6fa5', glow: '#ff85b8', glow2: '#ffb45f', accent: '#ffe08a',
    fog: '#4a1329', mote: '#ff9fc4', music: 'rot', dark: 0.18
  },
  { // 3 Blackspore Abyss
    id: 'abyss', name: 'BLACKSPORE ABYSS',
    skyTop: '#01040a', skyBot: '#04121c',
    far: '#061620', mid: '#0a2230', near: '#020a12',
    rock: '#0c1e28', rockLit: '#17394a', rockDark: '#030a10',
    crust: '#46e0ff', glow: '#6fe9ff', glow2: '#9d7bff', accent: '#c9fbff',
    fog: '#04121c', mote: '#6fe9ff', music: 'deep', dark: 0.62
  },
  { // 4 Heart of the Myceloth (boss)
    id: 'heart', name: 'HEART OF THE MYCELOTH',
    skyTop: '#14020c', skyBot: '#33061a',
    far: '#3d0a20', mid: '#54102c', near: '#210412',
    rock: '#3d1024', rockLit: '#631a38', rockDark: '#190410',
    crust: '#ff3b6b', glow: '#ff5c86', glow2: '#ffd166', accent: '#fff0b8',
    fog: '#4a0c22', mote: '#ff8fb0', music: 'boss', dark: 0.3
  }
];

// ---------------------------------------------------------------- backdrop
// Pre-rendered parallax layers (built once per level, tiled horizontally).
var SArt = {
  layers: [],      // [{img, par, y, alpha}]
  theme: THEMES[0],
  W: 1280,

  build: function (level) {
    this.layers = [];
    var th = level.theme;
    this.theme = th;
    var rng = makeRNG(level.seed * 7919 + 13);
    var LW = this.W, LH = VH + 260;

    // ---- far layer: sky gradient + distant mushroom silhouettes
    var f = offscreen(LW, LH);
    var g = f.x.createLinearGradient(0, 0, 0, LH);
    g.addColorStop(0, th.skyTop); g.addColorStop(0.62, th.skyBot); g.addColorStop(1, th.near);
    f.x.fillStyle = g; f.x.fillRect(0, 0, LW, LH);
    // soft glow pools
    for (var i = 0; i < 9; i++) {
      var px = rng.range(0, LW), py = rng.range(LH * 0.35, LH * 0.95), r = rng.range(90, 240);
      var rg = f.x.createRadialGradient(px, py, 0, px, py, r);
      rg.addColorStop(0, rgba(th.glow, 0.10)); rg.addColorStop(1, 'rgba(0,0,0,0)');
      f.x.fillStyle = rg; f.x.beginPath(); f.x.arc(px, py, r, 0, 6.2832); f.x.fill();
    }
    // distant giant mushrooms
    for (i = 0; i < 12; i++) {
      this._mushroom(f.x, rng.range(-40, LW + 40), LH * rng.range(0.72, 1.0), rng.range(28, 90),
        rgba(th.far, 0.85), rgba(th.glow, 0.13), rng);
    }
    this.layers.push({ img: f.c, par: 0.12, y: -120, alpha: 1 });

    // ---- mid layer: fungal towers / stalagmites
    var m = offscreen(LW, LH);
    for (i = 0; i < 16; i++) {
      var bx = rng.range(0, LW), bw = rng.range(40, 130), bh = rng.range(140, 400);
      var by = LH - bh * rng.range(0.55, 0.95);
      m.x.fillStyle = rgba(th.mid, 0.9);
      this._tower(m.x, bx, by, bw, bh, rng);
      // cap glow
      var cg = m.x.createRadialGradient(bx, by, 0, bx, by, bw * 1.5);
      cg.addColorStop(0, rgba(th.glow2, 0.16)); cg.addColorStop(1, 'rgba(0,0,0,0)');
      m.x.fillStyle = cg; m.x.beginPath(); m.x.arc(bx, by, bw * 1.5, 0, 6.2832); m.x.fill();
    }
    // hanging filaments
    m.x.strokeStyle = rgba(th.glow, 0.14); m.x.lineWidth = 2;
    for (i = 0; i < 40; i++) {
      var hx = rng.range(0, LW), hl = rng.range(40, 200);
      m.x.beginPath(); m.x.moveTo(hx, 0);
      m.x.quadraticCurveTo(hx + rng.range(-20, 20), hl * 0.6, hx + rng.range(-30, 30), hl);
      m.x.stroke();
      m.x.fillStyle = rgba(th.glow2, 0.5);
      m.x.beginPath(); m.x.arc(hx + rng.range(-30, 30), hl, 2.4, 0, 6.2832); m.x.fill();
    }
    this.layers.push({ img: m.c, par: 0.32, y: -60, alpha: 0.95 });

    // ---- near layer: dark fronds at the bottom edge
    var n = offscreen(LW, LH);
    n.x.fillStyle = rgba(th.near, 0.92);
    for (i = 0; i < 26; i++) {
      var fx = rng.range(0, LW), fh = rng.range(60, 220), fw = rng.range(14, 44);
      n.x.beginPath();
      n.x.moveTo(fx - fw, LH);
      n.x.quadraticCurveTo(fx, LH - fh, fx + fw, LH);
      n.x.closePath(); n.x.fill();
    }
    this.layers.push({ img: n.c, par: 0.55, y: 40, alpha: 0.8 });
  },

  _tower: function (x, bx, by, bw, bh, rng) {
    x.beginPath();
    x.moveTo(bx - bw * 0.5, by + bh);
    x.quadraticCurveTo(bx - bw * 0.32, by + bh * 0.4, bx - bw * 0.18, by);
    x.lineTo(bx + bw * 0.18, by);
    x.quadraticCurveTo(bx + bw * 0.32, by + bh * 0.4, bx + bw * 0.5, by + bh);
    x.closePath(); x.fill();
  },

  _mushroom: function (x, bx, by, s, col, glowCol, rng) {
    x.save();
    x.fillStyle = col;
    // stem
    x.beginPath();
    x.moveTo(bx - s * 0.16, by);
    x.quadraticCurveTo(bx - s * 0.1, by - s * 0.9, bx - s * 0.07, by - s * 1.5);
    x.lineTo(bx + s * 0.07, by - s * 1.5);
    x.quadraticCurveTo(bx + s * 0.1, by - s * 0.9, bx + s * 0.16, by);
    x.closePath(); x.fill();
    // cap
    x.beginPath();
    x.ellipse(bx, by - s * 1.5, s * 0.72, s * 0.42, 0, Math.PI, 0);
    x.closePath(); x.fill();
    // gills glow
    x.fillStyle = glowCol;
    x.beginPath();
    x.ellipse(bx, by - s * 1.5, s * 0.66, s * 0.2, 0, 0, Math.PI);
    x.closePath(); x.fill();
    x.restore();
  },

  drawBackdrop: function (ctx, level, t) {
    var th = level.theme;
    // base sky
    var g = ctx.createLinearGradient(0, Cam.y * 0.05, 0, VH);
    g.addColorStop(0, th.skyTop); g.addColorStop(1, th.skyBot);
    ctx.fillStyle = g; ctx.fillRect(0, 0, VW, VH);

    for (var i = 0; i < this.layers.length; i++) {
      var L = this.layers[i];
      var off = -((Cam.x * L.par) % this.W);
      if (off > 0) off -= this.W;
      var y = L.y - Cam.y * (0.06 + L.par * 0.22);
      ctx.globalAlpha = L.alpha;
      for (var k = 0; k < 3; k++) {
        var xx = off + k * this.W;
        if (xx > VW) break;
        ctx.drawImage(L.img, xx, y);
      }
      ctx.globalAlpha = 1;
    }
    // ambient motes
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    var rng = makeRNG(level.seed + 99);
    for (i = 0; i < 46; i++) {
      var bx = rng.range(0, level.w), by = rng.range(0, level.h);
      var sp = 0.35 + rng.range(0, 0.5);
      var mx = bx - Cam.x * sp, my = by - Cam.y * sp + Math.sin(t * (0.4 + sp) + i) * 14;
      mx = ((mx % VW) + VW) % VW;
      if (my < -20 || my > VH + 20) continue;
      var al = 0.18 + 0.22 * Math.sin(t * 1.6 + i * 2.1);
      ctx.globalAlpha = clamp(al, 0.04, 0.5);
      ctx.fillStyle = th.mote;
      var rr = 1 + rng.range(0, 2);
      ctx.beginPath(); ctx.arc(mx, my, rr, 0, 6.2832); ctx.fill();
    }
    ctx.restore();
  },

  // ---------------------------------------------------------------- terrain
  drawSolid: function (ctx, r, th, t, level) {
    var x = r.x, y = r.y, w = r.w, h = r.h;
    // body
    var g = ctx.createLinearGradient(0, y, 0, y + Math.min(h, 220));
    g.addColorStop(0, th.rockLit); g.addColorStop(0.25, th.rock); g.addColorStop(1, th.rockDark);
    ctx.fillStyle = g;
    ctx.fillRect(x, y, w, h);
    // blocky edge shading
    ctx.fillStyle = rgba(th.rockDark, 0.55);
    ctx.fillRect(x, y, 3, h); ctx.fillRect(x + w - 3, y, 3, h);
    // speckles
    var step = 26;
    for (var sx = x + 8; sx < x + w - 6; sx += step) {
      for (var sy = y + 10; sy < y + Math.min(h, 200); sy += step) {
        var hh = hash2(sx, sy);
        if (hh > 0.72) {
          ctx.fillStyle = rgba(hh > 0.9 ? th.rockLit : th.rockDark, 0.5);
          ctx.beginPath(); ctx.arc(sx + hh * 8, sy + hash2(sy, sx) * 8, 1 + hh * 2.2, 0, 6.2832); ctx.fill();
        }
      }
    }
    // glowing crust on the top surface
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    var cg = ctx.createLinearGradient(0, y - 2, 0, y + 16);
    cg.addColorStop(0, rgba(th.crust, 0.85)); cg.addColorStop(1, rgba(th.crust, 0));
    ctx.fillStyle = cg; ctx.fillRect(x, y - 2, w, 18);
    ctx.restore();
    ctx.fillStyle = mixHex(th.crust, '#ffffff', 0.35);
    ctx.fillRect(x, y - 1, w, 2);
    // little glowing tufts along the top
    for (var tx = x + 10; tx < x + w - 8; tx += 34) {
      var hv = hash2(tx * 0.7, y);
      if (hv > 0.55) {
        var th2 = 4 + hv * 9;
        ctx.strokeStyle = rgba(th.glow, 0.5); ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.moveTo(tx, y);
        ctx.quadraticCurveTo(tx + 3, y - th2 * 0.6, tx + 6 * (hv > 0.8 ? 1 : -1), y - th2);
        ctx.stroke();
        ctx.save(); ctx.globalCompositeOperation = 'lighter';
        ctx.fillStyle = rgba(th.glow2, 0.75);
        ctx.beginPath(); ctx.arc(tx + 6 * (hv > 0.8 ? 1 : -1), y - th2, 1.8, 0, 6.2832); ctx.fill();
        ctx.restore();
      }
    }
  },

  // hazard: spike fungus / rot thorns
  drawHazard: function (ctx, r, th, t) {
    var x = r.x, y = r.y, w = r.w, h = r.h;
    ctx.save();
    ctx.fillStyle = th.rockDark;
    ctx.fillRect(x, y + h - 6, w, 6);
    var n = Math.max(2, Math.floor(w / 16));
    var sw = w / n;
    ctx.beginPath();
    for (var i = 0; i < n; i++) {
      var sx = x + i * sw;
      ctx.moveTo(sx, y + h);
      ctx.lineTo(sx + sw * 0.5, y - 2 - hash1(sx) * 6);
      ctx.lineTo(sx + sw, y + h);
    }
    ctx.closePath();
    var g = ctx.createLinearGradient(0, y, 0, y + h);
    g.addColorStop(0, mixHex(th.crust, '#ffffff', 0.5));
    g.addColorStop(0.5, th.crust);
    g.addColorStop(1, th.rockDark);
    ctx.fillStyle = g; ctx.fill();
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    ctx.globalAlpha = 0.25 + 0.12 * Math.sin(t * 3);
    ctx.fillStyle = th.glow; ctx.fillRect(x, y - 4, w, h + 4);
    ctx.restore();
    ctx.restore();
  }
};

// ---------------------------------------------------------------- player: "Wick"
SArt.player = function (ctx, p, t) {
  var cx = p.x + p.w / 2, by = p.y + p.h;
  var th = SArt.theme;

  // dash afterimages
  if (p.trail) {
    for (var i = 0; i < p.trail.length; i++) {
      var tr = p.trail[i];
      var a = (i + 1) / p.trail.length * 0.35 * (tr.a || 1);
      ctx.save(); ctx.globalAlpha = a; ctx.globalCompositeOperation = 'lighter';
      SArt._wickBody(ctx, tr.x + tr.w / 2, tr.y + tr.h, tr.face, t, true, th, 0);
      ctx.restore();
    }
  }

  // scarf trail
  if (p.scarf && p.scarf.length > 2) {
    ctx.save();
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    for (var s = 0; s < p.scarf.length - 1; s++) {
      var k = 1 - s / p.scarf.length;
      ctx.strokeStyle = rgba('#ffb45c', 0.55 * k);
      ctx.lineWidth = 5 * k + 1;
      ctx.beginPath(); ctx.moveTo(p.scarf[s].x, p.scarf[s].y); ctx.lineTo(p.scarf[s + 1].x, p.scarf[s + 1].y); ctx.stroke();
    }
    ctx.restore();
  }

  var blink = 1;
  if (p.invuln > 0 && !p.dead) blink = (Math.floor(t * 22) % 2) ? 0.35 : 1;
  ctx.save();
  ctx.globalAlpha = blink;

  // aura
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  var ar = 46 + Math.sin(t * 3) * 4 + (p.dashT > 0 ? 26 : 0);
  var ag = ctx.createRadialGradient(cx, by - 20, 2, cx, by - 20, ar);
  ag.addColorStop(0, 'rgba(255,220,150,0.34)');
  ag.addColorStop(0.4, 'rgba(255,170,90,0.13)');
  ag.addColorStop(1, 'rgba(255,150,60,0)');
  ctx.fillStyle = ag; ctx.beginPath(); ctx.arc(cx, by - 20, ar, 0, 6.2832); ctx.fill();
  ctx.restore();

  // shadow
  if (p.groundY !== undefined) {
    ctx.save();
    ctx.globalAlpha = 0.28 * blink;
    ctx.fillStyle = '#000';
    ctx.beginPath(); ctx.ellipse(cx, p.groundY - 2, 13, 4, 0, 0, 6.2832); ctx.fill();
    ctx.restore();
  }

  ctx.save();
  ctx.translate(cx, by);
  ctx.scale(p.face * p.sx, p.sy);
  var hurtTint = p.hurtT > 0 ? 1 : 0;
  SArt._wickBody(ctx, 0, 0, 1, t, false, th, hurtTint, p);
  ctx.restore();
  ctx.restore();

  // attack slash
  if (p.attackT > 0) {
    var ap = 1 - p.attackT / p.ATK_TIME;
    ctx.save();
    ctx.translate(cx + p.face * 6, by - 20);
    ctx.scale(p.face, 1);
    ctx.globalCompositeOperation = 'lighter';
    var sweep = lerp(-1.15, 1.0, clamp(ap * 1.5, 0, 1));
    var R = 46 + ap * 12;
    ctx.globalAlpha = clamp(1.2 - ap * 1.3, 0, 1);
    var sg = ctx.createRadialGradient(0, 0, R * 0.35, 0, 0, R);
    sg.addColorStop(0, 'rgba(255,255,255,0)');
    sg.addColorStop(0.7, 'rgba(255,236,180,0.75)');
    sg.addColorStop(1, 'rgba(120,255,225,0)');
    ctx.fillStyle = sg;
    ctx.beginPath();
    ctx.arc(0, 0, R, sweep - 0.95, sweep + 0.35);
    ctx.arc(0, 0, R * 0.34, sweep + 0.35, sweep - 0.95, true);
    ctx.closePath(); ctx.fill();
    ctx.restore();
  }
};

SArt._wickBody = function (ctx, cx, by, face, t, ghost, th, hurt, p) {
  p = p || {};
  var run = p.runPhase || 0;
  var moving = Math.abs(p.vx || 0) > 20 && p.onGround;
  var bob = moving ? Math.sin(run * 2) * 1.6 : Math.sin(t * 2.2) * 1.1;
  var airLean = clamp((p.vy || 0) / 900, -0.25, 0.35);

  var core = hurt ? '#ff9a9a' : '#fff3d2';
  var mid  = hurt ? '#ff6b6b' : '#ffbe63';
  var edge = hurt ? '#ff3b6b' : '#7ffbe0';

  ctx.save();
  ctx.translate(0, bob);
  ctx.rotate(airLean * 0.25 * face);

  // ---- legs
  var l1 = moving ? Math.sin(run) * 5 : 0;
  var l2 = moving ? Math.sin(run + Math.PI) * 5 : 0;
  if (!p.onGround) { l1 = -3; l2 = 3; }
  ctx.fillStyle = mid;
  ctx.beginPath(); ctx.ellipse(-4 + l1 * 0.4, -2 + Math.abs(l1) * 0.1, 4.2, 3.2, 0, 0, 6.2832); ctx.fill();
  ctx.beginPath(); ctx.ellipse(4 + l2 * 0.4, -2 + Math.abs(l2) * 0.1, 4.2, 3.2, 0, 0, 6.2832); ctx.fill();

  // ---- cloak / body
  var sway = Math.sin(t * 6) * 1.5 - (p.vx || 0) * 0.012;
  ctx.beginPath();
  ctx.moveTo(0, -34);
  ctx.bezierCurveTo(-11, -30, -12 + sway * 0.3, -14, -10 + sway, -1);
  ctx.quadraticCurveTo(-5, -4, 0, -1);
  ctx.quadraticCurveTo(5, -4, 10 + sway, -1);
  ctx.bezierCurveTo(12 + sway * 0.3, -14, 11, -30, 0, -34);
  ctx.closePath();
  var bg = ctx.createLinearGradient(0, -34, 0, 0);
  bg.addColorStop(0, core); bg.addColorStop(0.55, mid); bg.addColorStop(1, mixHex(mid, edge, 0.45));
  ctx.fillStyle = bg; ctx.fill();
  ctx.strokeStyle = rgba(edge, 0.55); ctx.lineWidth = 1.2; ctx.stroke();

  // inner glow line
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  ctx.strokeStyle = rgba('#fff6dd', 0.5); ctx.lineWidth = 2;
  ctx.beginPath(); ctx.moveTo(-3, -28); ctx.quadraticCurveTo(-5, -16, -3 + sway, -4); ctx.stroke();
  ctx.restore();

  // ---- arms
  var armSw = moving ? Math.sin(run + Math.PI) * 4 : Math.sin(t * 2) * 1.2;
  ctx.strokeStyle = mid; ctx.lineWidth = 3.4; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(-7, -24); ctx.quadraticCurveTo(-11, -19 + armSw * 0.3, -9, -14 + armSw); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(7, -24); ctx.quadraticCurveTo(11, -19 - armSw * 0.3, 9, -14 - armSw); ctx.stroke();

  // ---- head: a little lantern bulb
  var hy = -40;
  ctx.save();
  ctx.translate(0, hy);
  // glass
  ctx.beginPath(); ctx.ellipse(0, 0, 9.5, 10.5, 0, 0, 6.2832);
  var hg = ctx.createRadialGradient(-2, -3, 1, 0, 0, 12);
  hg.addColorStop(0, '#fffdf2'); hg.addColorStop(0.6, core); hg.addColorStop(1, mid);
  ctx.fillStyle = hg; ctx.fill();
  ctx.strokeStyle = rgba(edge, 0.6); ctx.lineWidth = 1.3; ctx.stroke();
  // flame inside
  var fl = 0.75 + Math.sin(t * 17) * 0.12 + Math.sin(t * 7.3) * 0.08;
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  var fg = ctx.createRadialGradient(0, 1, 0.5, 0, 1, 9 * fl);
  fg.addColorStop(0, 'rgba(255,255,240,0.95)');
  fg.addColorStop(0.4, 'rgba(255,196,90,0.55)');
  fg.addColorStop(1, 'rgba(255,120,40,0)');
  ctx.fillStyle = fg;
  ctx.beginPath(); ctx.ellipse(0, 1, 6 * fl, 8 * fl, 0, 0, 6.2832); ctx.fill();
  ctx.restore();
  // eyes
  ctx.fillStyle = '#2a1a10';
  var eo = p.blink ? 0.6 : 2.6;
  ctx.beginPath(); ctx.ellipse(-3.2, -0.5, 1.5, eo, 0, 0, 6.2832); ctx.fill();
  ctx.beginPath(); ctx.ellipse(3.2, -0.5, 1.5, eo, 0, 0, 6.2832); ctx.fill();
  // little sprout on top
  ctx.strokeStyle = rgba(th.glow, 0.9); ctx.lineWidth = 1.6;
  ctx.beginPath(); ctx.moveTo(0, -10); ctx.quadraticCurveTo(2, -15, 6, -16 + Math.sin(t * 3) * 1.2); ctx.stroke();
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  ctx.fillStyle = th.glow2;
  ctx.beginPath(); ctx.arc(6, -16 + Math.sin(t * 3) * 1.2, 2.1, 0, 6.2832); ctx.fill();
  ctx.restore();
  ctx.restore();

  ctx.restore();
};

// ---------------------------------------------------------------- pickups & props
SArt.glimmer = function (ctx, x, y, t, seed, th) {
  var bob = Math.sin(t * 3 + seed) * 3;
  ctx.save();
  ctx.translate(x, y + bob);
  ctx.globalCompositeOperation = 'lighter';
  var r = 9 + Math.sin(t * 5 + seed) * 1.6;
  var g = ctx.createRadialGradient(0, 0, 0, 0, 0, r * 2);
  g.addColorStop(0, 'rgba(255,255,255,0.95)');
  g.addColorStop(0.25, rgba(th.accent, 0.75));
  g.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, r * 2, 0, 6.2832); ctx.fill();
  ctx.rotate(t * 1.6 + seed);
  ctx.fillStyle = '#fffdf0';
  ctx.beginPath();
  for (var i = 0; i < 4; i++) {
    var a = i * Math.PI / 2;
    ctx.lineTo(Math.cos(a) * r, Math.sin(a) * r);
    ctx.lineTo(Math.cos(a + Math.PI / 4) * r * 0.3, Math.sin(a + Math.PI / 4) * r * 0.3);
  }
  ctx.closePath(); ctx.fill();
  ctx.restore();
};

SArt.heartbud = function (ctx, x, y, t, seed, th) {
  var bob = Math.sin(t * 2.4 + seed) * 4;
  ctx.save();
  ctx.translate(x, y + bob);
  ctx.globalCompositeOperation = 'lighter';
  var g = ctx.createRadialGradient(0, 0, 0, 0, 0, 26);
  g.addColorStop(0, 'rgba(255,120,170,0.6)'); g.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, 26, 0, 6.2832); ctx.fill();
  ctx.globalCompositeOperation = 'source-over';
  var s = 1 + Math.sin(t * 6) * 0.06;
  ctx.scale(s, s);
  ctx.fillStyle = '#ff7aa8';
  ctx.beginPath();
  ctx.moveTo(0, 8);
  ctx.bezierCurveTo(-11, -1, -7, -11, 0, -5);
  ctx.bezierCurveTo(7, -11, 11, -1, 0, 8);
  ctx.closePath(); ctx.fill();
  ctx.strokeStyle = '#ffd9e6'; ctx.lineWidth = 1.4; ctx.stroke();
  ctx.fillStyle = '#fff';
  ctx.beginPath(); ctx.ellipse(-3, -3, 1.6, 2.4, -0.5, 0, 6.2832); ctx.fill();
  ctx.restore();
};

SArt.beacon = function (ctx, b, t, th) {
  var on = b.active;
  ctx.save();
  ctx.translate(b.x, b.y);
  // stem
  ctx.strokeStyle = rgba(th.rockDark, 0.9); ctx.lineWidth = 5; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(0, 0); ctx.quadraticCurveTo(3, -20, 0, -40); ctx.stroke();
  // bulb
  var pulse = on ? (0.7 + Math.sin(t * 3) * 0.3) : 0.18;
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  var g = ctx.createRadialGradient(0, -46, 1, 0, -46, on ? 54 : 22);
  g.addColorStop(0, rgba(on ? th.glow2 : '#557', 0.75 * pulse + 0.15));
  g.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, -46, on ? 54 : 22, 0, 6.2832); ctx.fill();
  ctx.restore();
  ctx.fillStyle = on ? mixHex(th.glow2, '#ffffff', 0.4) : '#334455';
  ctx.beginPath(); ctx.ellipse(0, -46, 7, 9, 0, 0, 6.2832); ctx.fill();
  if (on) {
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    ctx.strokeStyle = rgba(th.glow, 0.5);
    ctx.lineWidth = 2;
    var rr = 12 + ((t * 26) % 40);
    ctx.globalAlpha = clamp(1 - ((t * 26) % 40) / 40, 0, 1) * 0.7;
    ctx.beginPath(); ctx.arc(0, -46, rr, 0, 6.2832); ctx.stroke();
    ctx.restore();
  }
  ctx.restore();
};

SArt.portal = function (ctx, pt, t, th, open) {
  ctx.save();
  ctx.translate(pt.x, pt.y);
  var col = open ? th.glow : '#4a5a66';
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  var g = ctx.createRadialGradient(0, 0, 4, 0, 0, open ? 90 : 40);
  g.addColorStop(0, rgba(col, open ? 0.55 : 0.2)); g.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, open ? 90 : 40, 0, 6.2832); ctx.fill();
  ctx.restore();
  // arch of roots
  ctx.strokeStyle = rgba(th.rockDark, 0.95); ctx.lineWidth = 9; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(-30, 30); ctx.quadraticCurveTo(-34, -34, 0, -44);
  ctx.quadraticCurveTo(34, -34, 30, 30); ctx.stroke();
  ctx.strokeStyle = rgba(col, open ? 0.85 : 0.25); ctx.lineWidth = 3;
  ctx.beginPath(); ctx.moveTo(-30, 30); ctx.quadraticCurveTo(-34, -34, 0, -44);
  ctx.quadraticCurveTo(34, -34, 30, 30); ctx.stroke();
  if (open) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (var i = 0; i < 3; i++) {
      var ph = (t * 0.7 + i / 3) % 1;
      ctx.globalAlpha = (1 - ph) * 0.6;
      ctx.strokeStyle = rgba(th.glow2, 0.9); ctx.lineWidth = 2;
      ctx.beginPath(); ctx.ellipse(0, -6, 22 * (1 - ph) + 4, 30 * (1 - ph) + 6, 0, 0, 6.2832); ctx.stroke();
    }
    // rising sparks
    for (i = 0; i < 8; i++) {
      var sy = ((t * 40 + i * 27) % 70);
      ctx.globalAlpha = 1 - sy / 70;
      ctx.fillStyle = th.accent;
      ctx.beginPath(); ctx.arc(Math.sin(i * 2.3 + t) * 16, 24 - sy, 1.8, 0, 6.2832); ctx.fill();
    }
    ctx.restore();
  }
  ctx.restore();
};

// ---------------------------------------------------------------- enemies
// --- Gnasher: squat crawler, patrols then charges
SArt.gnasher = function (ctx, e, t, th) {
  var cx = e.x + e.w / 2, by = e.y + e.h;
  var flash = e.hurtT > 0;
  var body = flash ? '#ffffff' : mixHex(th.rockDark, '#000000', 0.1);
  var shell = flash ? '#ffffff' : mixHex(th.rock, '#000000', 0.05);
  var eye = e.state === 'wind' ? '#ff5252' : (flash ? '#ffffff' : '#ff8a3d');
  ctx.save();
  ctx.translate(cx, by);
  ctx.scale(e.dir, 1);
  var sq = e.state === 'wind' ? 0.9 : 1;
  ctx.scale(1 / sq, sq);
  // legs
  ctx.strokeStyle = body; ctx.lineWidth = 2.6; ctx.lineCap = 'round';
  for (var i = 0; i < 3; i++) {
    var lx = -10 + i * 10;
    var ph = Math.sin(e.anim * 9 + i * 2) * 3;
    ctx.beginPath(); ctx.moveTo(lx, -8); ctx.lineTo(lx - 4 + ph, 0); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(lx, -8); ctx.lineTo(lx + 5 - ph, 0); ctx.stroke();
  }
  // body
  ctx.beginPath();
  ctx.ellipse(0, -14, 16, 11, 0, 0, 6.2832);
  var g = ctx.createLinearGradient(0, -26, 0, -4);
  g.addColorStop(0, shell); g.addColorStop(1, body);
  ctx.fillStyle = g; ctx.fill();
  ctx.strokeStyle = rgba(th.crust, 0.35); ctx.lineWidth = 1.2; ctx.stroke();
  // ridges
  ctx.strokeStyle = rgba(th.crust, 0.28);
  for (i = 0; i < 3; i++) {
    ctx.beginPath(); ctx.arc(-2 + i * 5, -14, 8, -1.9, -0.5); ctx.stroke();
  }
  // head + mandibles
  ctx.fillStyle = body;
  ctx.beginPath(); ctx.ellipse(13, -12, 7, 6, 0, 0, 6.2832); ctx.fill();
  var mo = e.state === 'attack' ? 5 : (e.state === 'wind' ? 3.4 : 1.4);
  ctx.fillStyle = flash ? '#fff' : mixHex(th.crust, '#ffffff', 0.2);
  ctx.beginPath(); ctx.moveTo(17, -13); ctx.lineTo(25, -13 - mo); ctx.lineTo(19, -10); ctx.closePath(); ctx.fill();
  ctx.beginPath(); ctx.moveTo(17, -11); ctx.lineTo(25, -11 + mo); ctx.lineTo(19, -8); ctx.closePath(); ctx.fill();
  // eye
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  var eg = ctx.createRadialGradient(15, -15, 0, 15, -15, 8);
  eg.addColorStop(0, eye); eg.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = eg; ctx.beginPath(); ctx.arc(15, -15, 8, 0, 6.2832); ctx.fill();
  ctx.restore();
  ctx.fillStyle = '#fff';
  ctx.beginPath(); ctx.arc(15, -15, 1.7, 0, 6.2832); ctx.fill();
  ctx.restore();
};

// --- Drifter: floating jellyfish that bobs toward the player
SArt.drifter = function (ctx, e, t, th) {
  var cx = e.x + e.w / 2, cy = e.y + e.h / 2;
  var pulse = 0.85 + Math.sin(e.anim * 4) * 0.15;
  var flash = e.hurtT > 0;
  ctx.save();
  ctx.translate(cx, cy);
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  var g = ctx.createRadialGradient(0, 0, 2, 0, 0, 34);
  g.addColorStop(0, rgba(flash ? '#ffffff' : th.glow2, 0.4));
  g.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, 34, 0, 6.2832); ctx.fill();
  ctx.restore();
  // tentacles
  ctx.strokeStyle = rgba(flash ? '#ffffff' : th.glow, 0.7); ctx.lineWidth = 1.8; ctx.lineCap = 'round';
  for (var i = 0; i < 5; i++) {
    var tx = -8 + i * 4;
    ctx.beginPath(); ctx.moveTo(tx, 6);
    ctx.quadraticCurveTo(tx + Math.sin(e.anim * 5 + i) * 5, 16, tx + Math.sin(e.anim * 5 + i + 1) * 7, 26);
    ctx.stroke();
  }
  // bell
  ctx.beginPath();
  ctx.ellipse(0, 0, 13 * pulse, 11 * (2 - pulse), 0, Math.PI, 0);
  ctx.closePath();
  var bg = ctx.createLinearGradient(0, -12, 0, 8);
  bg.addColorStop(0, flash ? '#ffffff' : rgba(th.glow2, 0.95));
  bg.addColorStop(1, flash ? '#ffffff' : rgba(th.glow, 0.5));
  ctx.fillStyle = bg; ctx.fill();
  ctx.strokeStyle = rgba('#ffffff', 0.5); ctx.lineWidth = 1; ctx.stroke();
  // inner spots
  ctx.fillStyle = rgba('#ffffff', 0.75);
  for (i = 0; i < 3; i++) {
    ctx.beginPath(); ctx.arc(-5 + i * 5, -4 + Math.sin(i) * 2, 1.6, 0, 6.2832); ctx.fill();
  }
  ctx.restore();
};

// --- Spitter: rooted bulb that fires spore bolts
SArt.spitter = function (ctx, e, t, th) {
  var cx = e.x + e.w / 2, by = e.y + e.h;
  var charge = clamp(e.chargeT / e.CHARGE_TIME, 0, 1);
  var flash = e.hurtT > 0;
  ctx.save();
  ctx.translate(cx, by);
  ctx.scale(e.dir, 1);
  // stalk
  ctx.strokeStyle = flash ? '#fff' : th.rockDark; ctx.lineWidth = 8; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(0, 0);
  ctx.quadraticCurveTo(Math.sin(e.anim * 1.6) * 4, -18, Math.sin(e.anim * 1.6) * 3, -30);
  ctx.stroke();
  // bulb
  var open = charge * 0.55;
  ctx.save();
  ctx.translate(Math.sin(e.anim * 1.6) * 3, -36);
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  var g = ctx.createRadialGradient(0, 0, 1, 0, 0, 20 + charge * 26);
  g.addColorStop(0, rgba(th.glow2, 0.35 + charge * 0.5)); g.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, 20 + charge * 26, 0, 6.2832); ctx.fill();
  ctx.restore();
  // two petals
  for (var s = -1; s <= 1; s += 2) {
    ctx.save();
    ctx.rotate(s * open);
    ctx.beginPath();
    ctx.moveTo(0, 6);
    ctx.quadraticCurveTo(s * 15, -2, s * 6, -16);
    ctx.quadraticCurveTo(0, -8, 0, 6);
    ctx.closePath();
    var bg = ctx.createLinearGradient(0, -16, 0, 6);
    bg.addColorStop(0, flash ? '#ffffff' : mixHex(th.crust, '#ffffff', 0.25));
    bg.addColorStop(1, flash ? '#ffffff' : th.rock);
    ctx.fillStyle = bg; ctx.fill();
    ctx.strokeStyle = rgba(th.rockDark, 0.7); ctx.lineWidth = 1.2; ctx.stroke();
    ctx.restore();
  }
  // maw
  if (charge > 0.05) {
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    ctx.fillStyle = rgba('#ffffff', 0.5 + charge * 0.5);
    ctx.beginPath(); ctx.arc(0, -2, 3 + charge * 5, 0, 6.2832); ctx.fill();
    ctx.restore();
  }
  ctx.restore();
  ctx.restore();
};

// --- Husk: armoured fungus golem
SArt.husk = function (ctx, e, t, th) {
  var cx = e.x + e.w / 2, by = e.y + e.h;
  var flash = e.hurtT > 0;
  var wind = e.state === 'wind';
  ctx.save();
  ctx.translate(cx, by);
  ctx.scale(e.dir, 1);
  var lean = wind ? -0.12 : (e.state === 'attack' ? 0.16 : 0);
  ctx.rotate(lean);
  var step = Math.sin(e.anim * 6);
  // legs
  ctx.fillStyle = flash ? '#fff' : th.rockDark;
  ctx.fillRect(-16, -18 + step * 2, 12, 18);
  ctx.fillRect(4, -18 - step * 2, 12, 18);
  // torso
  ctx.beginPath();
  ctx.moveTo(-24, -18);
  ctx.quadraticCurveTo(-30, -48, -14, -58);
  ctx.lineTo(14, -58);
  ctx.quadraticCurveTo(30, -48, 24, -18);
  ctx.closePath();
  var g = ctx.createLinearGradient(0, -58, 0, -18);
  g.addColorStop(0, flash ? '#ffffff' : th.rockLit);
  g.addColorStop(1, flash ? '#ffffff' : th.rockDark);
  ctx.fillStyle = g; ctx.fill();
  ctx.strokeStyle = rgba(th.crust, wind ? 0.9 : 0.3); ctx.lineWidth = 2; ctx.stroke();
  // plates
  ctx.strokeStyle = rgba(th.rockDark, 0.8); ctx.lineWidth = 2;
  for (var i = 0; i < 3; i++) {
    ctx.beginPath(); ctx.moveTo(-22 + i * 3, -26 - i * 11); ctx.lineTo(22 - i * 3, -26 - i * 11); ctx.stroke();
  }
  // glowing cracks
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  ctx.strokeStyle = rgba(wind ? '#ff6b6b' : th.glow, 0.8); ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(-8, -52); ctx.lineTo(-2, -42); ctx.lineTo(-9, -34); ctx.lineTo(-3, -24);
  ctx.stroke();
  ctx.restore();
  // cap / head
  ctx.beginPath();
  ctx.ellipse(0, -60, 22, 11, 0, Math.PI, 0);
  ctx.closePath();
  ctx.fillStyle = flash ? '#fff' : mixHex(th.crust, th.rockDark, 0.35); ctx.fill();
  ctx.strokeStyle = rgba(th.rockDark, 0.8); ctx.lineWidth = 1.5; ctx.stroke();
  // eyes
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  ctx.fillStyle = wind ? '#ff5252' : (flash ? '#fff' : th.glow2);
  ctx.beginPath(); ctx.arc(8, -56, 2.6, 0, 6.2832); ctx.fill();
  ctx.beginPath(); ctx.arc(-2, -56, 2.2, 0, 6.2832); ctx.fill();
  ctx.restore();
  ctx.restore();
};

// --- Sporeling: hopping mine that bursts
SArt.sporeling = function (ctx, e, t, th) {
  var cx = e.x + e.w / 2, by = e.y + e.h;
  var flash = e.hurtT > 0;
  var s = 1 + Math.sin(e.anim * 8) * 0.08 + (e.fuse > 0 ? (1 - e.fuse) * 0.4 : 0);
  ctx.save();
  ctx.translate(cx, by);
  ctx.scale(s, 2 - s);
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  var col = e.fuse > 0 ? '#ff5252' : th.glow2;
  var g = ctx.createRadialGradient(0, -10, 1, 0, -10, 22 + (e.fuse > 0 ? 16 : 0));
  g.addColorStop(0, rgba(col, 0.5)); g.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, -10, 22 + (e.fuse > 0 ? 16 : 0), 0, 6.2832); ctx.fill();
  ctx.restore();
  ctx.beginPath(); ctx.ellipse(0, -10, 10, 9, 0, 0, 6.2832);
  ctx.fillStyle = flash ? '#ffffff' : mixHex(th.crust, th.rockDark, 0.25); ctx.fill();
  ctx.strokeStyle = rgba(th.rockDark, 0.8); ctx.lineWidth = 1.4; ctx.stroke();
  // spots
  ctx.fillStyle = rgba('#ffffff', 0.6);
  for (var i = 0; i < 3; i++) {
    ctx.beginPath(); ctx.arc(-4 + i * 4, -12 + (i % 2) * 4, 1.5, 0, 6.2832); ctx.fill();
  }
  // fuse spark
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  ctx.fillStyle = '#fff';
  ctx.beginPath(); ctx.arc(0, -20 - Math.sin(t * 20) * 1.5, 2, 0, 6.2832); ctx.fill();
  ctx.restore();
  ctx.restore();
};

// --- projectile (spore bolt)
SArt.bolt = function (ctx, b, t, th) {
  ctx.save();
  ctx.translate(b.x, b.y);
  ctx.rotate(Math.atan2(b.vy, b.vx));
  ctx.globalCompositeOperation = 'lighter';
  var g = ctx.createRadialGradient(0, 0, 0, 0, 0, 14);
  g.addColorStop(0, 'rgba(255,255,255,0.9)');
  g.addColorStop(0.35, rgba(th.glow2, 0.7));
  g.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, 14, 0, 6.2832); ctx.fill();
  ctx.fillStyle = mixHex(th.glow2, '#ffffff', 0.6);
  ctx.beginPath(); ctx.ellipse(0, 0, 7, 3.4, 0, 0, 6.2832); ctx.fill();
  ctx.restore();
};

// --- shockwave (boss ground wave)
SArt.wave = function (ctx, w, t, th) {
  ctx.save();
  ctx.translate(w.x, w.y);
  ctx.scale(w.dir, 1);
  ctx.globalCompositeOperation = 'lighter';
  var a = clamp(w.life / w.maxLife, 0, 1);
  ctx.globalAlpha = 0.35 + a * 0.5;
  var g = ctx.createLinearGradient(0, -40, 0, 10);
  g.addColorStop(0, 'rgba(0,0,0,0)');
  g.addColorStop(0.6, rgba(th.glow, 0.7));
  g.addColorStop(1, rgba('#ffffff', 0.5));
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.moveTo(-14, 8);
  ctx.quadraticCurveTo(0, -46 * a, 16, 8);
  ctx.closePath(); ctx.fill();
  ctx.restore();
};

// ---------------------------------------------------------------- BOSS: The Myceloth
SArt.boss = function (ctx, b, t, th) {
  var cx = b.x + b.w / 2, by = b.y + b.h;
  var ph = b.phase;
  var hurt = b.hurtT > 0;
  var coreCol = ph >= 2 ? '#ff5252' : (ph === 1 ? th.glow2 : th.glow);
  var skin = hurt ? '#ffffff' : mixHex(th.rock, '#2a0512', 0.45);
  var skin2 = hurt ? '#ffffff' : mixHex(th.rockLit, '#5a1030', 0.4);

  ctx.save();
  ctx.translate(cx, by);
  var breathe = 1 + Math.sin(t * 1.7) * 0.015 + (b.state === 'inflate' ? b.inflate * 0.12 : 0);
  ctx.scale(b.face * breathe, breathe);

  // ---- roots
  ctx.strokeStyle = skin; ctx.lineWidth = 12; ctx.lineCap = 'round';
  for (var i = -2; i <= 2; i++) {
    if (i === 0) continue;
    ctx.beginPath();
    ctx.moveTo(i * 26, -30);
    ctx.quadraticCurveTo(i * 52, -12, i * 74, 2);
    ctx.stroke();
  }

  // ---- torso (bulbous, ribbed)
  ctx.beginPath();
  ctx.moveTo(-58, -10);
  ctx.bezierCurveTo(-78, -70, -60, -132, 0, -140);
  ctx.bezierCurveTo(60, -132, 78, -70, 58, -10);
  ctx.closePath();
  var g = ctx.createLinearGradient(0, -140, 0, 0);
  g.addColorStop(0, skin2); g.addColorStop(0.6, skin); g.addColorStop(1, th.rockDark);
  ctx.fillStyle = g; ctx.fill();
  ctx.strokeStyle = rgba(th.crust, 0.35); ctx.lineWidth = 2.5; ctx.stroke();

  // ribs
  ctx.strokeStyle = rgba(th.rockDark, 0.55); ctx.lineWidth = 3;
  for (i = 0; i < 5; i++) {
    var ry = -30 - i * 22;
    ctx.beginPath();
    ctx.moveTo(-52 + i * 3, ry);
    ctx.quadraticCurveTo(0, ry - 12, 52 - i * 3, ry);
    ctx.stroke();
  }
  // glowing veins
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  ctx.strokeStyle = rgba(coreCol, 0.5 + (b.exposed ? 0.4 : 0)); ctx.lineWidth = 2;
  for (i = 0; i < 4; i++) {
    ctx.beginPath();
    ctx.moveTo(-30 + i * 20, -20);
    ctx.quadraticCurveTo(-20 + i * 18, -70, -34 + i * 22, -118);
    ctx.stroke();
  }
  ctx.restore();

  // ---- core (weak point)
  var cr = 17 + Math.sin(t * 4) * 2 + (b.exposed ? 6 : 0);
  ctx.save();
  ctx.translate(0, -78);
  ctx.globalCompositeOperation = 'lighter';
  var cg = ctx.createRadialGradient(0, 0, 1, 0, 0, cr * 3);
  cg.addColorStop(0, 'rgba(255,255,255,0.9)');
  cg.addColorStop(0.25, rgba(coreCol, 0.8));
  cg.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = cg; ctx.beginPath(); ctx.arc(0, 0, cr * 3, 0, 6.2832); ctx.fill();
  ctx.restore();
  ctx.save();
  ctx.translate(0, -78);
  ctx.fillStyle = hurt ? '#fff' : mixHex(coreCol, '#ffffff', 0.3);
  ctx.beginPath();
  for (i = 0; i < 6; i++) {
    var a2 = i * Math.PI / 3 + t * 0.4;
    ctx.lineTo(Math.cos(a2) * cr, Math.sin(a2) * cr);
  }
  ctx.closePath(); ctx.fill();
  ctx.strokeStyle = rgba('#ffffff', 0.7); ctx.lineWidth = 1.5; ctx.stroke();
  ctx.restore();

  // ---- arms / tendrils
  var armA = b.armL, armB = b.armR;
  ctx.strokeStyle = skin2; ctx.lineWidth = 15; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(-46, -104);
  ctx.quadraticCurveTo(-46 + armA.cx, -104 + armA.cy, -46 + armA.ex, -104 + armA.ey);
  ctx.stroke();
  ctx.beginPath(); ctx.moveTo(46, -104);
  ctx.quadraticCurveTo(46 + armB.cx, -104 + armB.cy, 46 + armB.ex, -104 + armB.ey);
  ctx.stroke();
  // claw tips glow
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  ctx.fillStyle = rgba(coreCol, 0.55);
  ctx.beginPath(); ctx.arc(-46 + armA.ex, -104 + armA.ey, 11, 0, 6.2832); ctx.fill();
  ctx.beginPath(); ctx.arc(46 + armB.ex, -104 + armB.ey, 11, 0, 6.2832); ctx.fill();
  ctx.restore();

  // ---- head: huge cap with an eye beneath
  ctx.save();
  ctx.translate(0, -140);
  ctx.rotate(b.headTilt || 0);
  ctx.beginPath();
  ctx.ellipse(0, -16, 86, 40, 0, Math.PI, 0);
  ctx.closePath();
  var hg = ctx.createLinearGradient(0, -56, 0, -16);
  hg.addColorStop(0, mixHex(skin2, '#ffffff', 0.12)); hg.addColorStop(1, skin);
  ctx.fillStyle = hg; ctx.fill();
  ctx.strokeStyle = rgba(th.crust, 0.4); ctx.lineWidth = 2.5; ctx.stroke();
  // spots on cap
  ctx.fillStyle = rgba(coreCol, 0.28);
  for (i = 0; i < 6; i++) {
    var sx = -60 + i * 24, sy = -26 - Math.abs(Math.sin(i)) * 16;
    ctx.beginPath(); ctx.ellipse(sx, sy, 7, 5, 0, 0, 6.2832); ctx.fill();
  }
  // gill glow under cap
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  ctx.fillStyle = rgba(coreCol, 0.45 + (b.roar > 0 ? 0.4 : 0));
  ctx.beginPath(); ctx.ellipse(0, -16, 78, 12, 0, 0, Math.PI); ctx.fill();
  ctx.restore();
  // the eye
  var eo = b.eyeOpen;
  ctx.save();
  ctx.translate(0, -14);
  ctx.beginPath();
  ctx.ellipse(0, 0, 34, Math.max(1.5, 17 * eo), 0, 0, 6.2832);
  ctx.fillStyle = hurt ? '#fff' : '#12040a'; ctx.fill();
  if (eo > 0.15) {
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    var ig = ctx.createRadialGradient(b.lookX * 12, 0, 1, b.lookX * 12, 0, 16);
    ig.addColorStop(0, '#ffffff'); ig.addColorStop(0.4, coreCol); ig.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = ig;
    ctx.beginPath(); ctx.ellipse(b.lookX * 12, 0, 15, Math.max(1, 14 * eo), 0, 0, 6.2832); ctx.fill();
    ctx.restore();
    ctx.fillStyle = '#0a0206';
    ctx.beginPath(); ctx.ellipse(b.lookX * 12, 0, 4, Math.max(0.8, 11 * eo), 0, 0, 6.2832); ctx.fill();
  }
  ctx.restore();
  ctx.restore();

  ctx.restore();
};

// ================================================================= the kit's art API (wraps the code above)
// Each function is (ctx, thing, env); env.theme is the level's theme object, env.t the clock.
(function () {
  function use(env) { SArt.theme = env.theme && env.theme.skyTop ? env.theme : THEMES[0]; return SArt.theme; }
  function ensure(level) { if (SArt.built !== level) { SArt.build(level); SArt.built = level; } }

  Forge.content.art = {
    backdrop: function (ctx, level, env) { ensure(level); use(env); SArt.drawBackdrop(ctx, level, env.t); },
    solid: function (ctx, r, env) {
      var th = use(env), t = env.t;
      if (r.kind === 'wall' || r.kind === 'ceil') {
        var g = ctx.createLinearGradient(0, r.y, 0, r.y + r.h);
        g.addColorStop(0, th.rockDark); g.addColorStop(1, '#000000');
        ctx.fillStyle = g; ctx.fillRect(r.x, r.y, r.w, r.h); return;
      }
      if (r.kind === 'mover') {
        ctx.save();
        SArt.drawSolid(ctx, r, th, t, env.level);
        ctx.globalCompositeOperation = 'lighter';
        ctx.fillStyle = rgba(th.glow, 0.25 + 0.12 * Math.sin(t * 4));
        ctx.fillRect(r.x, r.y + r.h - 3, r.w, 3);
        ctx.restore();
        ctx.strokeStyle = rgba(th.rockDark, 0.8); ctx.lineWidth = 3;
        ctx.beginPath(); ctx.moveTo(r.x + r.w / 2, r.y); ctx.lineTo(r.x + r.w / 2, r.y - 300); ctx.stroke();
        return;
      }
      SArt.drawSolid(ctx, r, th, t, env.level);
    },
    hazard: function (ctx, r, env) { SArt.drawHazard(ctx, r, use(env), env.t); },
    player: function (ctx, p, env) { use(env); SArt.player(ctx, p, env.t); },
    enemies: {
      gnasher: function (ctx, e, env) { SArt.gnasher(ctx, e, env.t, use(env)); },
      drifter: function (ctx, e, env) { SArt.drifter(ctx, e, env.t, use(env)); },
      spitter: function (ctx, e, env) { SArt.spitter(ctx, e, env.t, use(env)); },
      husk: function (ctx, e, env) { SArt.husk(ctx, e, env.t, use(env)); },
      sporeling: function (ctx, e, env) { SArt.sporeling(ctx, e, env.t, use(env)); }
    },
    boss: function (ctx, b, env) { SArt.boss(ctx, b, env.t, use(env)); },
    pickup: function (ctx, pk, env) {
      if (pk.kind === 'heal') SArt.heartbud(ctx, pk.x, pk.y, env.t, pk.seed, use(env));
      else SArt.glimmer(ctx, pk.x, pk.y, env.t, pk.seed, use(env));
    },
    checkpoint: function (ctx, c, env) { SArt.beacon(ctx, c, env.t, use(env)); },
    exit: function (ctx, ex, env) { SArt.portal(ctx, { x: ex.x, y: ex.y - 30 }, env.t, use(env), ex.open); },
    projectile: function (ctx, b, env) { SArt.bolt(ctx, b, env.t, use(env)); },
    wave: function (ctx, w, env) { SArt.wave(ctx, w, env.t, use(env)); },
    pillar: function (ctx, td, env) {         // the Myceloth's tendrils
      var th = use(env), t = env.t;
      ctx.save(); ctx.translate(td.x, td.y);
      if (td.phase === 'tele') {
        var a = 0.35 + 0.35 * Math.sin(t * 22);
        ctx.globalCompositeOperation = 'lighter';
        ctx.strokeStyle = rgba('#ff6b6b', a); ctx.lineWidth = 3;
        ctx.beginPath(); ctx.moveTo(-14, 0); ctx.lineTo(14, 0); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(0, -4); ctx.lineTo(0, -30); ctx.stroke();
      } else {
        var hgt = 78 * td.risen;
        ctx.fillStyle = th.rockDark;
        ctx.beginPath(); ctx.moveTo(-13, 4); ctx.quadraticCurveTo(-6, -hgt * 0.6, 0, -hgt); ctx.quadraticCurveTo(6, -hgt * 0.6, 13, 4); ctx.closePath(); ctx.fill();
        ctx.save(); ctx.globalCompositeOperation = 'lighter';
        ctx.strokeStyle = rgba(th.crust, 0.8); ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(-6, 0); ctx.quadraticCurveTo(-2, -hgt * 0.6, 0, -hgt + 4); ctx.stroke(); ctx.restore();
        ctx.fillStyle = mixHex(th.crust, '#ffffff', 0.4);
        ctx.beginPath(); ctx.ellipse(0, -hgt, 6, 4, 0, 0, 6.2832); ctx.fill();
      }
      ctx.restore();
    },
    debris: function (ctx, d, env) {
      var th = use(env);
      ctx.save(); ctx.translate(d.x, d.y); ctx.rotate(d.rot);
      ctx.fillStyle = th.rockLit;
      ctx.beginPath(); ctx.moveTo(-d.size, 0); ctx.lineTo(0, -d.size); ctx.lineTo(d.size, 0); ctx.lineTo(0, d.size * 0.7); ctx.closePath(); ctx.fill();
      ctx.strokeStyle = rgba(th.crust, 0.5); ctx.lineWidth = 1; ctx.stroke();
      ctx.restore();
    },
    heart: function (ctx, x, y, on, low, env) {      // health "orbs"
      var th = use(env), pulse = low ? (0.6 + 0.4 * Math.sin(env.t * 8)) : 1;
      ctx.save(); ctx.translate(x, y);
      if (on) {
        ctx.globalCompositeOperation = 'lighter';
        var g = ctx.createRadialGradient(0, 0, 1, 0, 0, 20);
        g.addColorStop(0, 'rgba(255,240,200,' + (0.85 * pulse) + ')');
        g.addColorStop(0.35, low ? 'rgba(255,90,90,0.6)' : 'rgba(255,190,110,0.45)');
        g.addColorStop(1, 'rgba(0,0,0,0)');
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, 20, 0, 6.2832); ctx.fill();
        ctx.globalCompositeOperation = 'source-over';
        ctx.fillStyle = low ? '#ff8a8a' : '#fff3d2';
      } else ctx.fillStyle = 'rgba(20,32,40,0.85)';
      ctx.beginPath(); ctx.ellipse(0, 0, 8.5, 10, 0, 0, 6.2832); ctx.fill();
      ctx.strokeStyle = on ? rgba(th.glow2, 0.9) : 'rgba(120,150,170,0.4)'; ctx.lineWidth = 1.6; ctx.stroke();
      ctx.restore();
    },
    coinIcon: function (ctx, x, y, env) { SArt.glimmer(ctx, x, y, env.t, 1.3, use(env)); }
  };
})();

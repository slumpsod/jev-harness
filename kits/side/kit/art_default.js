/* ============================================================
   FORGE side kit - art_default.js
   Sensible default drawing for everything, driven by the palette in
   content/config.js. A game replaces any of these in content/art.js.
   Every function is (ctx, thing, env). env = { t, level, theme, cam, pal(name) }.
   ============================================================ */
"use strict";

Forge.defaultArt = (function () {
  var P = function (k) { return Forge.pal(k); };

  function roundRect(ctx, x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y); ctx.lineTo(x + w - r, y); ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r); ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    ctx.lineTo(x + r, y + h); ctx.quadraticCurveTo(x, y + h, x, y + h - r);
    ctx.lineTo(x, y + r); ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  }
  function eyes(ctx, x, y, gap, r, look) {
    ctx.fillStyle = '#ffffff';
    ctx.beginPath(); ctx.arc(x - gap, y, r, 0, 6.2832); ctx.arc(x + gap, y, r, 0, 6.2832); ctx.fill();
    ctx.fillStyle = '#10141c';
    ctx.beginPath(); ctx.arc(x - gap + look, y, r * 0.5, 0, 6.2832); ctx.arc(x + gap + look, y, r * 0.5, 0, 6.2832); ctx.fill();
  }

  var A = {
    roundRect: roundRect,

    // ---- backdrop: three parallax layers built once per level
    prepare: function (level) {
      var LW = 1280, LH = VH + 260, rng = makeRNG(num(level.seed, 1) * 7919 + 13), i, layers = [];
      var th = level.theme || {};
      var col = function (k, d) { return th[k] || P(d); };
      var far = offscreen(LW, LH), g = far.x.createLinearGradient(0, 0, 0, LH);
      g.addColorStop(0, col('skyTop', 'bgTop')); g.addColorStop(1, col('skyBot', 'bgBot'));
      far.x.fillStyle = g; far.x.fillRect(0, 0, LW, LH);
      for (i = 0; i < 40; i++) {                                   // stars / specks
        far.x.fillStyle = rgba('#ffffff', rng.range(0.05, 0.4));
        far.x.fillRect(rng.range(0, LW), rng.range(0, LH * 0.6), 2, 2);
      }
      layers.push({ img: far.c, par: 0.1, y: -120, alpha: 1 });
      var hill = function (color, par, base, amp, alpha) {
        var o = offscreen(LW, LH), ph = rng.range(0, 6), x;
        o.x.fillStyle = color; o.x.beginPath(); o.x.moveTo(0, LH);
        for (x = 0; x <= LW; x += 20) o.x.lineTo(x, base + Math.sin(x / LW * 6.2832 * 2 + ph) * amp + Math.sin(x / LW * 6.2832 * 5 + ph * 2) * amp * 0.4);
        o.x.lineTo(LW, LH); o.x.closePath(); o.x.fill();
        layers.push({ img: o.c, par: par, y: -60, alpha: alpha });
      };
      hill(col('far', 'far'), 0.22, LH * 0.62, 50, 1);
      hill(col('mid', 'mid'), 0.4, LH * 0.74, 44, 1);
      hill(col('near', 'near'), 0.6, LH * 0.86, 34, 0.95);
      level._bd = layers;
    },
    backdrop: function (ctx, level, env) {
      var th = level.theme || {};
      var g = ctx.createLinearGradient(0, 0, 0, VH);
      g.addColorStop(0, th.skyTop || P('bgTop')); g.addColorStop(1, th.skyBot || P('bgBot'));
      ctx.fillStyle = g; ctx.fillRect(0, 0, VW, VH);
      var layers = level._bd;
      if (!layers) { A.prepare(level); layers = level._bd; }
      for (var i = 0; i < layers.length; i++) {
        var Ly = layers[i], W = 1280;
        var off = -((Forge.Cam.x * Ly.par) % W); if (off > 0) off -= W;
        var y = Ly.y - Forge.Cam.y * (0.06 + Ly.par * 0.22);
        ctx.globalAlpha = Ly.alpha;
        for (var k = 0; k < 3; k++) { var xx = off + k * W; if (xx > VW) break; ctx.drawImage(Ly.img, xx, y); }
        ctx.globalAlpha = 1;
      }
    },

    // ---- terrain: r.kind is 'tile' (merged solid blocks), 'oneway', 'mover', 'wall', or whatever a platform's `kind` says
    solid: function (ctx, r, env) {
      var x = r.x, y = r.y, w = r.w, h = r.h;
      if (r.kind === 'wall') { ctx.fillStyle = P('groundDark'); ctx.fillRect(x, y, w, h); return; }
      if (r.oneWay) {
        ctx.fillStyle = P('groundLight'); roundRect(ctx, x, y, w, Math.min(h, 14), 5); ctx.fill();
        ctx.fillStyle = rgba('#000000', 0.25); ctx.fillRect(x + 3, y + 10, w - 6, 3);
        return;
      }
      var g = ctx.createLinearGradient(0, y, 0, y + Math.min(h, 200));
      g.addColorStop(0, P('groundLight')); g.addColorStop(0.2, P('ground')); g.addColorStop(1, P('groundDark'));
      ctx.fillStyle = g; ctx.fillRect(x, y, w, h);
      ctx.fillStyle = P('crust'); ctx.fillRect(x, y - 1, w, 6);
      ctx.fillStyle = rgba('#000000', 0.18);
      for (var sx = x; sx < x + w; sx += TILE) ctx.fillRect(sx, y + 6, 1, Math.min(h, 200));
      for (var sy = y + TILE; sy < y + Math.min(h, 200); sy += TILE) ctx.fillRect(x, sy, w, 1);
    },
    hazard: function (ctx, r, env) {
      var n = Math.max(2, Math.floor(r.w / 16)), sw = r.w / n, i;
      ctx.fillStyle = P('hazard'); ctx.beginPath();
      for (i = 0; i < n; i++) {
        if (r.hang) { ctx.moveTo(r.x + i * sw, r.y); ctx.lineTo(r.x + i * sw + sw / 2, r.y + r.h); ctx.lineTo(r.x + (i + 1) * sw, r.y); }
        else { ctx.moveTo(r.x + i * sw, r.y + r.h); ctx.lineTo(r.x + i * sw + sw / 2, r.y - 2); ctx.lineTo(r.x + (i + 1) * sw, r.y + r.h); }
      }
      ctx.fill();
    },

    // ---- the player (kit draws the rim light around whatever this draws)
    player: function (ctx, p, env) {
      var cx = p.x + p.w / 2, by = p.y + p.h, t = env.t;
      var blink = (p.invuln > 0 && !p.dead) ? ((Math.floor(t * 22) % 2) ? 0.35 : 1) : 1;
      if (p.trail) for (var i = 0; i < p.trail.length; i++) {
        var tr = p.trail[i]; ctx.save(); ctx.globalAlpha = (i + 1) / p.trail.length * 0.3;
        ctx.fillStyle = P('player'); roundRect(ctx, tr.x, tr.y, tr.w, tr.h, 8); ctx.fill(); ctx.restore();
      }
      if (p.groundY !== undefined) { ctx.fillStyle = 'rgba(0,0,0,0.28)'; ctx.beginPath(); ctx.ellipse(cx, p.groundY - 2, 13, 4, 0, 0, 6.2832); ctx.fill(); }
      ctx.save(); ctx.globalAlpha = blink;
      ctx.translate(cx, by); ctx.scale(p.face * p.sx, p.sy);
      var run = (p.onGround && Math.abs(p.vx) > 20) ? Math.sin(p.runPhase * 2) * 3 : 0;
      var hurt = p.hurtT > 0;
      ctx.fillStyle = hurt ? '#ff9a9a' : P('player');
      roundRect(ctx, -p.w / 2, -p.h + 4 + run * 0.2, p.w, p.h - 8, 9); ctx.fill();
      ctx.fillStyle = mixHex(hurt ? '#ff6b6b' : P('player'), '#000000', 0.3);
      ctx.fillRect(-9 + run, -6, 7, 6); ctx.fillRect(2 - run, -6, 7, 6);
      if (p.attackT > 0) {
        ctx.fillStyle = 'rgba(255,255,255,0.6)'; ctx.beginPath(); ctx.arc(14, -p.h * 0.5, 20, -1, 1); ctx.lineTo(14, -p.h * 0.5); ctx.fill();
      }
      eyes(ctx, 4, -p.h + 14, 4, 3.2, 1);
      ctx.restore();
    },

    // ---- enemies: the default for each behaviour. content/art.js `enemies: { kind: fn }` replaces one kind.
    enemies: {
      walker: function (ctx, e, env) {
        var col = e.def.color || P('enemy'), cx = e.x + e.w / 2, by = e.y + e.h, f = e.hurtT > 0;
        ctx.save(); ctx.translate(cx, by); ctx.scale(e.dir, 1);
        ctx.fillStyle = f ? '#ffffff' : col; roundRect(ctx, -e.w / 2, -e.h, e.w, e.h, 10); ctx.fill();
        ctx.fillStyle = 'rgba(0,0,0,0.25)'; ctx.fillRect(-e.w / 2 + 3, -5 + Math.sin(e.anim * 9) * 1.5, e.w - 6, 4);
        eyes(ctx, e.w * 0.18, -e.h * 0.6, e.w * 0.16, 3, 1.2);
        ctx.restore();
      },
      flyer: function (ctx, e, env) {
        var col = e.def.color || P('enemy'), cx = e.x + e.w / 2, cy = e.y + e.h / 2, f = e.hurtT > 0, fl = Math.sin(e.anim * 14) * 7;
        ctx.save(); ctx.translate(cx, cy);
        ctx.fillStyle = f ? '#fff' : mixHex(col, '#ffffff', 0.25);
        ctx.beginPath(); ctx.moveTo(0, -2); ctx.lineTo(-e.w * 0.9, -8 - fl); ctx.lineTo(-e.w * 0.3, 4); ctx.fill();
        ctx.beginPath(); ctx.moveTo(0, -2); ctx.lineTo(e.w * 0.9, -8 - fl); ctx.lineTo(e.w * 0.3, 4); ctx.fill();
        ctx.fillStyle = f ? '#fff' : col; ctx.beginPath(); ctx.arc(0, 0, e.w * 0.42, 0, 6.2832); ctx.fill();
        eyes(ctx, 0, -2, 4, 2.8, e.dir);
        ctx.restore();
      },
      shooter: function (ctx, e, env) {
        var col = e.def.color || P('enemy'), cx = e.x + e.w / 2, by = e.y + e.h, f = e.hurtT > 0;
        var ch = clamp(e.chargeT / e.CHARGE_TIME, 0, 1);
        ctx.save(); ctx.translate(cx, by); ctx.scale(e.dir, 1);
        ctx.fillStyle = f ? '#fff' : mixHex(col, '#000000', 0.3); roundRect(ctx, -e.w / 2, -e.h * 0.55, e.w, e.h * 0.55, 6); ctx.fill();
        ctx.fillStyle = f ? '#fff' : col; roundRect(ctx, -e.w * 0.4, -e.h, e.w * 0.8, e.h * 0.5, 8); ctx.fill();
        ctx.fillStyle = '#10141c'; ctx.fillRect(e.w * 0.1, -e.h * 0.8, e.w * 0.55, 7);
        ctx.fillStyle = rgba('#ffffff', 0.3 + ch * 0.7); ctx.beginPath(); ctx.arc(e.w * 0.4, -e.h * 0.8 + 3.5, 3 + ch * 5, 0, 6.2832); ctx.fill();
        ctx.restore();
      },
      charger: function (ctx, e, env) {
        var col = e.def.color || P('enemy'), cx = e.x + e.w / 2, by = e.y + e.h, f = e.hurtT > 0, wind = e.state === 'wind';
        ctx.save(); ctx.translate(cx, by); ctx.scale(e.dir, 1); ctx.rotate(wind ? -0.08 : (e.state === 'attack' ? 0.08 : 0));
        ctx.fillStyle = f ? '#fff' : col; roundRect(ctx, -e.w / 2, -e.h, e.w, e.h, 8); ctx.fill();
        ctx.fillStyle = f ? '#fff' : '#f0e8d8';
        ctx.beginPath(); ctx.moveTo(e.w * 0.3, -e.h); ctx.lineTo(e.w * 0.5, -e.h - 9); ctx.lineTo(e.w * 0.14, -e.h + 2); ctx.fill();
        eyes(ctx, e.w * 0.18, -e.h * 0.62, e.w * 0.14, 3, 1.4);
        if (e.state === 'stun') { ctx.fillStyle = P('coin'); ctx.fillRect(-4, -e.h - 8, 8, 4); }
        ctx.restore();
      },
      hopper: function (ctx, e, env) {
        var col = e.def.color || P('enemy'), cx = e.x + e.w / 2, by = e.y + e.h, f = e.hurtT > 0;
        var s = 1 + Math.sin(e.anim * 8) * 0.08 + (e.fuse > 0 ? 0.3 : 0);
        ctx.save(); ctx.translate(cx, by); ctx.scale(s, 2 - s);
        ctx.fillStyle = f ? '#fff' : (e.fuse > 0 ? '#ff5252' : col);
        ctx.beginPath(); ctx.ellipse(0, -e.h / 2, e.w / 2, e.h / 2, 0, 0, 6.2832); ctx.fill();
        eyes(ctx, 0, -e.h * 0.55, e.w * 0.18, 2.6, e.dir);
        ctx.restore();
      }
    },

    // ---- boss
    boss: function (ctx, b, env) {
      var col = b.data.color || P('boss'), hurt = b.hurtT > 0, cx = b.x + b.w / 2, by = b.y + b.h;
      ctx.save(); ctx.translate(cx, by); ctx.scale(b.face || 1, 1);
      var squat = (b.state === 'slam' || b.state === 'stunned') ? 0.95 : 1;
      ctx.scale(1, squat);
      ctx.fillStyle = hurt ? '#fff' : col; roundRect(ctx, -b.w / 2, -b.h, b.w, b.h, Math.min(40, b.w / 3)); ctx.fill();
      ctx.fillStyle = rgba('#000000', 0.22); ctx.fillRect(-b.w / 2 + 8, -b.h * 0.3, b.w - 16, 6);
      var eo = b.state === 'sleep' ? 0.1 : 1;
      ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.ellipse(b.w * 0.15, -b.h * 0.62, b.w * 0.14, b.h * 0.1 * eo + 1, 0, 0, 6.2832); ctx.fill();
      ctx.fillStyle = b.exposed ? P('danger') : '#10141c'; ctx.beginPath(); ctx.arc(b.w * 0.18, -b.h * 0.62, b.w * 0.05 * eo + 1, 0, 6.2832); ctx.fill();
      ctx.restore();
    },

    // ---- pickups and props
    pickup: function (ctx, pk, env) {
      var bob = Math.sin(env.t * 3 + pk.seed) * 3;
      ctx.save(); ctx.translate(pk.x, pk.y + bob);
      if (pk.kind === 'heal') {
        ctx.fillStyle = P('heal'); ctx.beginPath(); ctx.moveTo(0, 8); ctx.bezierCurveTo(-12, -1, -8, -11, 0, -5); ctx.bezierCurveTo(8, -11, 12, -1, 0, 8); ctx.fill();
      } else {
        ctx.scale(Math.cos(env.t * 3 + pk.seed) * 0.5 + 0.55, 1);
        ctx.fillStyle = P('coin'); ctx.beginPath(); ctx.arc(0, 0, 8, 0, 6.2832); ctx.fill();
        ctx.strokeStyle = rgba('#000000', 0.3); ctx.lineWidth = 2; ctx.stroke();
      }
      ctx.restore();
    },
    checkpoint: function (ctx, c, env) {
      ctx.save(); ctx.translate(c.x, c.y);
      ctx.fillStyle = P('groundDark'); ctx.fillRect(-2, -48, 4, 48);
      ctx.fillStyle = c.active ? P('accent') : '#6a7488';
      ctx.beginPath(); ctx.moveTo(2, -48); ctx.lineTo(24, -42 + Math.sin(env.t * 4) * 2); ctx.lineTo(2, -32); ctx.fill();
      ctx.restore();
    },
    exit: function (ctx, ex, env) {
      ctx.save(); ctx.translate(ex.x, ex.y - 30);
      var col = ex.open ? P('accent') : '#4a5260';
      ctx.fillStyle = rgba(col, ex.open ? 0.28 + 0.1 * Math.sin(env.t * 4) : 0.15); roundRect(ctx, -22, -30, 44, 60, 20); ctx.fill();
      ctx.strokeStyle = col; ctx.lineWidth = 4; roundRect(ctx, -22, -30, 44, 60, 20); ctx.stroke();
      ctx.restore();
    },
    projectile: function (ctx, b, env) {
      ctx.save(); ctx.translate(b.x, b.y);
      ctx.fillStyle = rgba(P('danger'), 0.35); ctx.beginPath(); ctx.arc(0, 0, b.size * 1.9, 0, 6.2832); ctx.fill();
      ctx.fillStyle = '#ffffff'; ctx.beginPath(); ctx.arc(0, 0, b.size * 0.8, 0, 6.2832); ctx.fill();
      ctx.restore();
    },
    wave: function (ctx, w, env) {
      ctx.save(); ctx.translate(w.x, w.y); ctx.scale(w.dir, 1);
      ctx.globalAlpha = 0.4 + 0.5 * clamp(w.life / w.maxLife, 0, 1);
      ctx.fillStyle = P('accent2'); ctx.beginPath(); ctx.moveTo(-14, 8); ctx.quadraticCurveTo(0, -46, 16, 8); ctx.closePath(); ctx.fill();
      ctx.restore();
    },
    pillar: function (ctx, td, env) {
      ctx.save(); ctx.translate(td.x, td.y);
      if (td.phase === 'tele') {
        ctx.strokeStyle = rgba(P('danger'), 0.4 + 0.35 * Math.sin(env.t * 22)); ctx.lineWidth = 3;
        ctx.beginPath(); ctx.moveTo(-14, 0); ctx.lineTo(14, 0); ctx.stroke();
      } else {
        var hgt = 78 * td.risen;
        ctx.fillStyle = P('groundDark'); ctx.beginPath(); ctx.moveTo(-13, 4); ctx.lineTo(-5, -hgt); ctx.lineTo(5, -hgt); ctx.lineTo(13, 4); ctx.fill();
      }
      ctx.restore();
    },
    debris: function (ctx, d, env) {
      ctx.save(); ctx.translate(d.x, d.y); ctx.rotate(d.rot);
      ctx.fillStyle = P('groundLight'); ctx.fillRect(-d.size / 2, -d.size / 2, d.size, d.size);
      ctx.restore();
    },

    // ---- HUD pieces
    heart: function (ctx, x, y, on, low, env) {
      ctx.save(); ctx.translate(x, y);
      ctx.fillStyle = on ? (low ? '#ff6b6b' : P('heal')) : 'rgba(255,255,255,0.14)';
      ctx.beginPath(); ctx.moveTo(0, 9); ctx.bezierCurveTo(-14, -1, -9, -13, 0, -6); ctx.bezierCurveTo(9, -13, 14, -1, 0, 9); ctx.fill();
      ctx.restore();
    },
    coinIcon: function (ctx, x, y, env) { A.pickup(ctx, { x: x, y: y, kind: 'coin', seed: 1 }, env); }
  };
  return A;
})();

// Resolve the art the game actually uses: defaults, replaced piece by piece by content/art.js.
Forge.buildArt = function () {
  var d = Forge.defaultArt, c = Forge.content.art || {}, a = {}, k;
  for (k in d) a[k] = d[k];
  for (k in c) if (k !== 'enemies') a[k] = c[k];
  a.enemies = {};
  for (k in d.enemies) a.enemies[k] = d.enemies[k];
  for (k in (c.enemies || {})) a.enemies[k] = c.enemies[k];
  a.enemyDraw = function (ctx, e, env) {
    var fn = a.enemies[e.kind] || a.enemies[e.behavior] || a.enemies.walker;
    fn(ctx, e, env);
  };
  Forge.art = a;
  return a;
};

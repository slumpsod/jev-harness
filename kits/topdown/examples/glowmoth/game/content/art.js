/* GLOWMOTH art: its own tiles, moth, creatures, boss, bolts and door vines. Every piece is drawn here: the kit draws no art of its own.
   Every function is (ctx, thing, env). Things are drawn around their centre (x, y). */
"use strict";
(function () {
  function disc(ctx, x, y, r, c) { ctx.fillStyle = c; ctx.beginPath(); ctx.arc(x, y, Math.max(0.4, r), 0, 6.2832); ctx.fill(); }
  function glow(ctx, x, y, r, c) {
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    var g = ctx.createRadialGradient(x, y, 0, x, y, r); g.addColorStop(0, c); g.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, r, 0, 6.2832); ctx.fill(); ctx.restore();
  }
  function flash(e, c) { return e.hurtT > 0 ? '#ffffff' : c; }
  function line(ctx, e, frac, len, col) {
    ctx.save(); ctx.globalAlpha = 0.25 + 0.5 * frac; ctx.strokeStyle = col; ctx.lineWidth = 2 + 3 * frac;
    ctx.beginPath(); ctx.moveTo(e.x, e.y); ctx.lineTo(e.x + Math.cos(e.face) * len, e.y + Math.sin(e.face) * len); ctx.stroke(); ctx.restore();
  }

  Forge.content.art = {
    tile: function (ctx, kind, x, y, s, env) {
      var P = env.pal, h = hash2(x * 0.1, y * 0.1);
      if (kind === 'wall') {                                       // roots and stone
        ctx.fillStyle = P('wallDark'); ctx.fillRect(x, y, s, s);
        ctx.fillStyle = P('wall'); ctx.fillRect(x + 1, y + 1, s - 2, s - 6);
        ctx.fillStyle = P('wallTop'); ctx.globalAlpha = 0.5 + h * 0.4; ctx.fillRect(x + 2, y, 6 + h * 12, 3); ctx.globalAlpha = 1;
        return;
      }
      ctx.fillStyle = h > 0.5 ? P('floor') : P('floorAlt'); ctx.fillRect(x, y, s, s);
      if (h > 0.8) { disc(ctx, x + 6 + h * 12, y + 8 + h * 10, 1.6, 'rgba(182,255,106,0.55)'); }
      if (h < 0.08) { ctx.strokeStyle = 'rgba(63,174,122,0.35)'; ctx.beginPath(); ctx.moveTo(x + 3, y + 26); ctx.quadraticCurveTo(x + 14, y + 6, x + 27, y + 12); ctx.stroke(); }
    },
    spikes: function (ctx, r, env) {                               // glowing thorns
      ctx.save(); ctx.fillStyle = '#1a0a14'; ctx.fillRect(r.x, r.y, r.w, r.h);
      ctx.fillStyle = '#ff6ac0'; for (var i = 0; i < 4; i++) { var sx = r.x + 3 + i * 7; ctx.beginPath(); ctx.moveTo(sx, r.y + r.h - 3); ctx.lineTo(sx + 3.5, r.y + 4 + (i % 2) * 3); ctx.lineTo(sx + 7, r.y + r.h - 3); ctx.fill(); }
      ctx.restore();
    },
    door: function (ctx, d, env) {                                 // closed doors are knotted vines, open ones glow
      var T = Forge.TILE, t0 = d.tiles[0], t1 = d.tiles[1], x = t0[0] * T, y = t0[1] * T, w = (t1[0] - t0[0] + 1) * T, h = (t1[1] - t0[1] + 1) * T;
      ctx.save();
      if (d.open) { glow(ctx, x + w / 2, y + h / 2, 44, 'rgba(182,255,106,0.55)'); ctx.fillStyle = 'rgba(0,0,0,0.5)'; ctx.fillRect(x, y, w, h); }
      else {
        ctx.fillStyle = '#0a1a12'; ctx.fillRect(x, y, w, h);
        ctx.strokeStyle = d.locked ? '#a03a5a' : '#3a6a4a'; ctx.lineWidth = 4;
        for (var i = 0; i < 4; i++) { ctx.beginPath(); if (d.dir === 'n' || d.dir === 's') { ctx.moveTo(x + 6 + i * 16, y); ctx.bezierCurveTo(x + 24 + i * 16, y + h / 3, x - 6 + i * 16, y + h * 2 / 3, x + 8 + i * 16, y + h); } else { ctx.moveTo(x, y + 6 + i * 16); ctx.bezierCurveTo(x + w / 3, y + 24 + i * 16, x + w * 2 / 3, y - 6 + i * 16, x + w, y + 8 + i * 16); } ctx.stroke(); }
      }
      ctx.restore();
    },
    player: function (ctx, p, env) {                                // a small moth: wings flap, the abdomen glows
      var flap = Math.sin(p.animT * 22) * 0.35, a = p.aim || 0;
      glow(ctx, p.x, p.y, 34, 'rgba(255,226,122,0.35)');
      ctx.save(); ctx.translate(p.x, p.y);
      ctx.fillStyle = p.hurtT > 0 ? '#ffffff' : '#fff2c8';
      for (var s = -1; s <= 1; s += 2) { ctx.save(); ctx.rotate(s * (0.9 + flap)); ctx.beginPath(); ctx.ellipse(0, -11, 6, 13, 0, 0, 6.2832); ctx.fill(); ctx.restore(); }
      disc(ctx, 0, 0, 6.5, p.hurtT > 0 ? '#ffffff' : '#ffe27a'); disc(ctx, Math.cos(a) * 4, Math.sin(a) * 4, 2.3, '#3a2a10');
      ctx.restore();
    },
    bolt: function (ctx, b, env) { glow(ctx, b.x, b.y, b.size * 3.2, 'rgba(255,242,168,0.8)'); disc(ctx, b.x, b.y, b.size * 0.75, '#ffffff'); },
    bullet: function (ctx, b, env) { glow(ctx, b.x, b.y, b.r * 3, b.col); disc(ctx, b.x, b.y, b.r * 0.8, '#fff0fa'); },
    pickup: function (ctx, k, env) {
      var bob = Math.sin(k.t * 5 + k.seed * 6) * 2;
      if (k.kind === 'gold') { glow(ctx, k.x, k.y + bob, 14, 'rgba(182,255,106,0.6)'); disc(ctx, k.x, k.y + bob, 4, '#e8ffb0'); }
      else if (k.kind === 'upgrade') { glow(ctx, k.x, k.y + bob, 30, 'rgba(255,226,122,0.7)'); ctx.save(); ctx.translate(k.x, k.y + bob); ctx.rotate(k.t); ctx.fillStyle = '#ffe27a'; ctx.fillRect(-6, -6, 12, 12); ctx.restore(); }
      else Forge.content.art.heart(ctx, k.x, k.y + bob, true, false, env);
    },
    enemies: {
      mite: function (ctx, e) {
        var c = flash(e, e.def.color), r = e.w * 0.5, w = Math.sin(e.t * 14) * 2;
        ctx.fillStyle = 'rgba(0,0,0,0.25)'; ctx.beginPath(); ctx.ellipse(e.x, e.y + 8, r, r * 0.4, 0, 0, 6.2832); ctx.fill();
        for (var i = -1; i <= 1; i += 2) for (var j = 0; j < 3; j++) { ctx.strokeStyle = c; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(e.x, e.y); ctx.lineTo(e.x + i * (r + 5), e.y + (j - 1) * 7 + w * i * 0.5); ctx.stroke(); }
        disc(ctx, e.x, e.y, r, c); disc(ctx, e.x + Math.cos(e.face) * 4, e.y + Math.sin(e.face) * 4, 3, '#fff'); disc(ctx, e.x + Math.cos(e.face) * 5, e.y + Math.sin(e.face) * 5, 1.4, '#200');
      },
      wisp: function (ctx, e) { glow(ctx, e.x, e.y, 22, 'rgba(122,234,255,0.7)'); disc(ctx, e.x, e.y, e.w * 0.45, flash(e, '#aef4ff')); },
      puffcap: function (ctx, e) {
        var c = flash(e, e.def.color), r = e.w * 0.5;
        if (e.state === 'aim') line(ctx, e, Math.min(1, e.stateT / e.def.chargeS), 300, '#ff6ac0');
        ctx.fillStyle = '#e8d8e0'; ctx.fillRect(e.x - 4, e.y, 8, r);
        ctx.fillStyle = c; ctx.beginPath(); ctx.ellipse(e.x, e.y - 2, r * 1.15, r * (0.85 + (e.state === 'aim' ? 0.15 : 0)), 0, Math.PI, 0); ctx.fill();
        ctx.fillRect(e.x - r * 1.15, e.y - 2, r * 2.3, 5);
        disc(ctx, e.x - 6, e.y - 8, 2.5, '#ffe0f0'); disc(ctx, e.x + 5, e.y - 5, 2, '#ffe0f0');
      },
      beetle: function (ctx, e) {
        var c = flash(e, e.state === 'stun' ? '#8aa09a' : e.def.color), r = e.w * 0.5;
        if (e.state === 'wind') line(ctx, e, Math.min(1, e.stateT / e.def.windS), 240, '#ffc860');
        ctx.save(); ctx.translate(e.x, e.y); ctx.rotate(e.face);
        ctx.fillStyle = c; ctx.beginPath(); ctx.ellipse(0, 0, r * 1.05, r * 0.85, 0, 0, 6.2832); ctx.fill();
        ctx.strokeStyle = 'rgba(0,0,0,0.4)'; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(-r, 0); ctx.lineTo(r * 0.6, 0); ctx.stroke();
        ctx.fillStyle = '#c8ffb0'; ctx.beginPath(); ctx.moveTo(r, -4); ctx.lineTo(r + 9, 0); ctx.lineTo(r, 4); ctx.fill();
        ctx.restore();
      },
      sporeling: function (ctx, e) { glow(ctx, e.x, e.y, 12, 'rgba(224,255,138,0.5)'); disc(ctx, e.x, e.y, e.w * 0.45, flash(e, e.def.color)); disc(ctx, e.x + Math.cos(e.face) * 2, e.y + Math.sin(e.face) * 2, 1.6, '#fff'); },
      thorn: function (ctx, e) {                                    // a thorny stump that aims two shots
        var c = flash(e, e.def.color), r = e.w * 0.5;
        if (e.state === 'aim') line(ctx, e, Math.min(1, e.stateT / e.def.chargeS), 300, '#ff6ac0');
        ctx.fillStyle = '#0a1a12'; ctx.beginPath(); ctx.arc(e.x, e.y, r, 0, 6.2832); ctx.fill();
        ctx.fillStyle = c; for (var i = 0; i < 7; i++) { var a = i * 0.8976 + e.t * 0.3; ctx.beginPath(); ctx.moveTo(e.x + Math.cos(a - 0.3) * r * 0.7, e.y + Math.sin(a - 0.3) * r * 0.7); ctx.lineTo(e.x + Math.cos(a) * (r + 7), e.y + Math.sin(a) * (r + 7)); ctx.lineTo(e.x + Math.cos(a + 0.3) * r * 0.7, e.y + Math.sin(a + 0.3) * r * 0.7); ctx.fill(); }
        disc(ctx, e.x, e.y, r * 0.45, e.state === 'aim' ? '#ffffff' : '#ff6ac0');
      },
      bloom: function (ctx, e) {                                    // a flower that spins out a spiral of shots
        var c = flash(e, e.def.color), r = e.w * 0.5;
        glow(ctx, e.x, e.y, r * 2, 'rgba(255,138,176,0.4)');
        for (var i = 0; i < 6; i++) { var a = i * 1.0472 + e.t * 0.9; disc(ctx, e.x + Math.cos(a) * r * 0.7, e.y + Math.sin(a) * r * 0.7, r * 0.45, c); }
        disc(ctx, e.x, e.y, r * 0.45, '#ffe27a'); disc(ctx, e.x, e.y, r * 0.2, e.state === 'aim' ? '#ffffff' : '#ff6ac0');
      },
      gloop: function (ctx, e) {
        var c = flash(e, e.def.color), r = e.w * 0.5, k = 1 + Math.sin(e.t * 5) * 0.08;
        ctx.fillStyle = c; ctx.beginPath(); ctx.ellipse(e.x, e.y, r * k, r / k, 0, 0, 6.2832); ctx.fill();
        disc(ctx, e.x - r * 0.3, e.y - r * 0.3, r * 0.28, 'rgba(255,255,255,0.3)'); disc(ctx, e.x + r * 0.2, e.y, r * 0.2, '#fff'); disc(ctx, e.x + r * 0.26, e.y, r * 0.1, '#200');
      }
    },
    portal: function (ctx, p, env) {                               // a ring of green light spiralling down
      glow(ctx, p.x, p.y, p.r * 2 + Math.sin(p.t * 5) * 3, 'rgba(182,255,106,0.7)');
      ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.t * 2); ctx.strokeStyle = '#ffe27a'; ctx.lineWidth = 3; ctx.beginPath(); ctx.arc(0, 0, p.r, 0, 4.7); ctx.stroke();
      ctx.rotate(-p.t * 3.5); ctx.strokeStyle = '#b6ff6a'; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(0, 0, p.r * 0.6, 0, 4.2); ctx.stroke(); ctx.restore();
      disc(ctx, p.x, p.y, 4, '#ffffff');
    },
    zone: function (ctx, z, env) {                                 // the lamp's blast warning: a filling pink disc
      if (z.t < 0) return;
      var f = Math.min(1, z.t / z.delay);
      ctx.save(); ctx.globalAlpha = z.blown ? Math.max(0, 1 - (z.t - z.delay) / 0.3) * 0.6 : 0.18 + 0.2 * f;
      disc(ctx, z.x, z.y, z.r, z.blown ? '#fff2a8' : '#ff6ac0');
      ctx.globalAlpha = 0.8; ctx.strokeStyle = '#ff6ac0'; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(z.x, z.y, z.r * (z.blown ? 1 : f), 0, 6.2832); ctx.stroke(); ctx.restore();
    },
    heart: function (ctx, x, y, on, low, env) {                    // a heart that glows when full
      ctx.save(); ctx.translate(x, y);
      ctx.fillStyle = on ? (low ? '#ff6b6b' : env.pal('heal')) : 'rgba(255,255,255,0.14)';
      ctx.beginPath(); ctx.moveTo(0, 9); ctx.bezierCurveTo(-14, -1, -9, -13, 0, -6); ctx.bezierCurveTo(9, -13, 14, -1, 0, 9); ctx.fill();
      ctx.restore();
    },
    coinIcon: function (ctx, x, y, env) { glow(ctx, x, y, 14, 'rgba(182,255,106,0.6)'); disc(ctx, x, y, 5, '#e8ffb0'); },
    upgradeIcon: function (ctx, u, x, y, env) {                    // a glowing seed in the upgrade's colour
      var c = u.color || '#ffe27a'; glow(ctx, x, y, 34, rgba(c, 0.5)); disc(ctx, x, y, 16, c); disc(ctx, x - 4, y - 4, 5, 'rgba(255,255,255,0.6)');
    },
    boss: function (ctx, b, env) {                                  // the Lampmother: a huge moth around a burning lamp
      var r = Math.max(b.w, b.h) * 0.5, t = b.t, hurt = b.hurtT > 0;
      if (b.dead) { ctx.save(); ctx.globalAlpha = Math.max(0, 1 - b.stateT); glow(ctx, b.x, b.y, r * (2 + b.stateT * 3), 'rgba(255,200,96,0.9)'); ctx.restore(); return; }
      glow(ctx, b.x, b.y, r * 2.2 + Math.sin(t * 4) * 8, b.phase > 1 ? 'rgba(255,106,192,0.5)' : 'rgba(255,170,70,0.5)');
      ctx.save(); ctx.translate(b.x, b.y);
      var flap = Math.sin(t * (4 + b.phase * 2)) * 0.18;
      ctx.fillStyle = hurt ? '#ffffff' : (b.phase > 1 ? '#a04a7a' : '#a8601a');
      for (var s = -1; s <= 1; s += 2) { ctx.save(); ctx.rotate(s * (1.05 + flap)); ctx.beginPath(); ctx.ellipse(0, -r * 0.55, r * 0.5, r * 1.0, 0, 0, 6.2832); ctx.fill(); ctx.fillStyle = 'rgba(255,255,255,0.18)'; ctx.beginPath(); ctx.ellipse(0, -r * 0.6, r * 0.22, r * 0.55, 0, 0, 6.2832); ctx.fill(); ctx.restore(); ctx.fillStyle = hurt ? '#ffffff' : (b.phase > 1 ? '#a04a7a' : '#a8601a'); }
      disc(ctx, 0, 0, r * 0.62, hurt ? '#ffffff' : '#4a2a14'); disc(ctx, 0, 0, r * 0.4 + Math.sin(t * 6) * 3, '#ffe9a0'); disc(ctx, 0, 0, r * 0.22, '#ffffff');
      disc(ctx, Math.cos(b.face) * r * 0.12, Math.sin(b.face) * r * 0.12, r * 0.1, '#3a1a08');
      if (!b.hittable) { ctx.strokeStyle = 'rgba(255,240,200,0.9)'; ctx.lineWidth = 4; ctx.beginPath(); ctx.arc(0, 0, r + 8 + Math.sin(t * 14) * 2, 0, 6.2832); ctx.stroke(); }
      ctx.restore();
    },
    upgradeIcons: {
      twin: function (ctx, u, x, y) { disc(ctx, x - 11, y, 9, u.color); disc(ctx, x + 11, y, 9, u.color); glow(ctx, x, y, 34, 'rgba(255,138,58,0.5)'); },
      cocoon: function (ctx, u, x, y) { ctx.fillStyle = u.color; ctx.beginPath(); ctx.ellipse(x, y, 13, 22, 0, 0, 6.2832); ctx.fill(); ctx.strokeStyle = 'rgba(0,0,0,0.3)'; ctx.lineWidth = 2; for (var i = -12; i < 14; i += 8) { ctx.beginPath(); ctx.moveTo(x - 12, y + i); ctx.lineTo(x + 12, y + i + 4); ctx.stroke(); } }
    },
    titleHero: function (ctx, env) { var p = { x: 0, y: 0, aim: 0.3, animT: env.t, hurtT: 0 }; ctx.save(); ctx.translate(480, 170); ctx.scale(3.4, 3.4); Forge.content.art.player(ctx, p, env); ctx.restore(); }
  };
})();

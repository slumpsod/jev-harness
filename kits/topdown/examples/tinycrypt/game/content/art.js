/* TINY CRYPT art: all of it is drawn here (the kit draws nothing). One look: flat stone and bone, thick dark rims,
   one candle-yellow accent. Every function is (ctx, thing, env). Things are drawn around their centre (x, y). */
"use strict";
(function () {
  var TAU = 6.2832;
  function disc(ctx, x, y, r, c) { ctx.fillStyle = c; ctx.beginPath(); ctx.arc(x, y, Math.max(0.5, r), 0, TAU); ctx.fill(); }
  function ring(ctx, x, y, r, c, w) { ctx.strokeStyle = c; ctx.lineWidth = w; ctx.beginPath(); ctx.arc(x, y, r, 0, TAU); ctx.stroke(); }
  function shadow(ctx, x, y, w) { ctx.fillStyle = 'rgba(0,0,0,0.3)'; ctx.beginPath(); ctx.ellipse(x, y + w * 0.4, w * 0.5, w * 0.2, 0, 0, TAU); ctx.fill(); }
  function flash(e, c) { return e.hurtT > 0 ? '#ffffff' : c; }
  function aimLine(ctx, e, frac, len, col) {
    ctx.save(); ctx.globalAlpha = 0.25 + 0.5 * frac; ctx.strokeStyle = col; ctx.lineWidth = 2 + 3 * frac;
    ctx.beginPath(); ctx.moveTo(e.x, e.y); ctx.lineTo(e.x + Math.cos(e.face) * len, e.y + Math.sin(e.face) * len); ctx.stroke(); ctx.restore();
  }
  function heartPath(ctx) { ctx.beginPath(); ctx.moveTo(0, 8); ctx.bezierCurveTo(-13, -1, -8, -12, 0, -5); ctx.bezierCurveTo(8, -12, 13, -1, 0, 8); ctx.fill(); }

  var art = {
    // ---- the crypt floor: flagstones with cracks, walls of stacked blocks
    tile: function (ctx, kind, x, y, s, env) {
      var P = env.pal;
      if (kind === 'wall') {
        ctx.fillStyle = P('wallDark'); ctx.fillRect(x, y, s, s);
        ctx.fillStyle = P('wall'); ctx.fillRect(x, y, s, s - 6);
        ctx.fillStyle = P('wallTop'); ctx.fillRect(x, y, s, 3);
        ctx.fillStyle = 'rgba(0,0,0,0.25)'; ctx.fillRect(x, y + 11, s, 1); ctx.fillRect(x + (hash2(x, y) > 0.5 ? 10 : 20), y + 3, 1, 8);
        return;
      }
      ctx.fillStyle = hash2(x, y) > 0.5 ? P('floor') : P('floorAlt'); ctx.fillRect(x, y, s, s);
      ctx.fillStyle = 'rgba(255,255,255,0.03)'; ctx.fillRect(x, y, s, 1); ctx.fillRect(x, y, 1, s);
      if (hash2(x + 3, y + 7) > 0.88) { ctx.strokeStyle = 'rgba(0,0,0,0.3)'; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(x + 4, y + 6); ctx.lineTo(x + 15, y + 17); ctx.lineTo(x + 24, y + 14); ctx.stroke(); }
    },
    spikes: function (ctx, r, env) {                    // bone spikes in a dark pit
      ctx.save(); ctx.fillStyle = '#14101e'; ctx.fillRect(r.x, r.y, r.w, r.h);
      ctx.fillStyle = env.pal('hazard');
      for (var i = 0; i < 3; i++) { var sx = r.x + 3 + i * 9; ctx.beginPath(); ctx.moveTo(sx, r.y + r.h - 4); ctx.lineTo(sx + 4.5, r.y + 5); ctx.lineTo(sx + 9, r.y + r.h - 4); ctx.fill(); }
      ctx.restore();
    },
    door: function (ctx, d, env) {                      // d: { dir, tiles: [[gx, gy], [gx, gy]], open, locked }
      var T = Forge.TILE, t0 = d.tiles[0], t1 = d.tiles[1], P = env.pal;
      var x = t0[0] * T, y = t0[1] * T, w = (t1[0] - t0[0] + 1) * T, h = (t1[1] - t0[1] + 1) * T, i;
      ctx.save();
      if (d.open) {
        ctx.fillStyle = 'rgba(0,0,0,0.55)'; ctx.fillRect(x, y, w, h);
        ctx.strokeStyle = rgba(P('door'), 0.5 + 0.3 * Math.sin(env.t * 4)); ctx.lineWidth = 2; ctx.strokeRect(x + 2, y + 2, w - 4, h - 4);
      } else {
        ctx.fillStyle = '#0e0a14'; ctx.fillRect(x, y, w, h);
        ctx.fillStyle = d.locked ? P('doorLocked') : '#6a6070'; ctx.fillRect(x + 3, y + 3, w - 6, h - 6);
        ctx.fillStyle = 'rgba(0,0,0,0.4)';
        if (d.dir === 'n' || d.dir === 's') for (i = 1; i < 4; i++) ctx.fillRect(x + (w / 4) * i - 1, y + 3, 2, h - 6);
        else for (i = 1; i < 4; i++) ctx.fillRect(x + 3, y + (h / 4) * i - 1, w - 6, 2);
      }
      ctx.restore();
    },
    portal: function (ctx, p, env) {                    // a ring of candle light with a pale core
      var P = env.pal;
      ctx.save(); ctx.translate(p.x, p.y);
      var g = ctx.createRadialGradient(0, 0, 2, 0, 0, p.r * 1.8);
      g.addColorStop(0, '#ffffff'); g.addColorStop(0.35, P('accent')); g.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.globalCompositeOperation = 'lighter'; ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, p.r * 1.8 + Math.sin(p.t * 5) * 3, 0, TAU); ctx.fill();
      ctx.globalCompositeOperation = 'source-over'; ctx.rotate(p.t * 2); ring(ctx, 0, 0, p.r, P('accent2'), 3);
      ctx.restore();
    },
    zone: function (ctx, z, env) {                      // the abbot's blast warning: a filling disc, then a flash
      if (z.t < 0) return;
      var f = Math.min(1, z.t / z.delay), P = env.pal;
      ctx.save(); ctx.globalAlpha = z.blown ? Math.max(0, 1 - (z.t - z.delay) / 0.3) * 0.6 : 0.18 + 0.2 * f;
      disc(ctx, z.x, z.y, z.r, z.blown ? '#ffffff' : P('danger'));
      ctx.globalAlpha = 0.8; ring(ctx, z.x, z.y, z.r * (z.blown ? 1 : f), P('danger'), 2);
      ctx.restore();
    },

    // ---- the hero: a little ghost-lamp bearer, round with a lantern held toward the aim
    player: function (ctx, p, env) {
      var P = env.pal, a = p.aim || 0, bob = Math.sin(p.animT * 12) * (Math.hypot(p.vx, p.vy) > 20 ? 1.2 : 0.4);
      shadow(ctx, p.x, p.y + 4, 22);
      ctx.save(); ctx.translate(p.x, p.y + bob);
      ctx.save(); ctx.rotate(a); ctx.fillStyle = '#3a2a1a'; ctx.fillRect(6, -3, 12 + (p.shootT > 0 ? 3 : 0), 6); disc(ctx, 20 + (p.shootT > 0 ? 3 : 0), 0, 4, P('accent2')); ctx.restore();
      if (p.dashT > 0) { ctx.globalAlpha = 0.4; disc(ctx, -p.dashX * 10, -p.dashY * 10, p.w * 0.5, P('accent')); ctx.globalAlpha = 1; }
      disc(ctx, 0, 0, p.w * 0.52, p.hurtT > 0 ? '#ffffff' : P('player'));
      disc(ctx, 0, 2, p.w * 0.3, 'rgba(255,255,255,0.2)');
      disc(ctx, Math.cos(a) * 3 - 3, Math.sin(a) * 3 - 2, 2.4, '#10141c'); disc(ctx, Math.cos(a) * 3 + 4, Math.sin(a) * 3 - 2, 2.4, '#10141c');
      ctx.restore();
    },
    bolt: function (ctx, b, env) {                      // the hero's shot: a short bright streak
      ctx.save(); ctx.globalCompositeOperation = 'lighter';
      ctx.strokeStyle = env.pal('bolt'); ctx.lineWidth = b.size * 0.9; ctx.lineCap = 'round';
      ctx.beginPath(); ctx.moveTo(b.x, b.y); ctx.lineTo(b.x - Math.cos(b.ang) * 14, b.y - Math.sin(b.ang) * 14); ctx.stroke();
      ctx.restore(); disc(ctx, b.x, b.y, b.size * 0.8, '#ffffff');
    },
    bullet: function (ctx, b, env) {                    // enemy shot: a coloured orb with a pale middle
      ctx.save(); ctx.globalCompositeOperation = 'lighter'; disc(ctx, b.x, b.y, b.r * 1.7, rgba(b.col, 0.28)); ctx.restore();
      disc(ctx, b.x, b.y, b.r, b.col); disc(ctx, b.x, b.y, b.r * 0.45, '#ffffff');
    },

    // ---- the five crypt dwellers
    enemies: {
      skull: function (ctx, e, env) {                   // a floating skull that chases
        var r = e.w * 0.5;
        shadow(ctx, e.x, e.y + 3, e.w);
        disc(ctx, e.x, e.y, r, flash(e, e.def.color)); ctx.fillStyle = flash(e, e.def.color); ctx.fillRect(e.x - r * 0.5, e.y + r * 0.5, r, r * 0.55);
        disc(ctx, e.x - r * 0.35, e.y - r * 0.1, r * 0.28, '#1c1828'); disc(ctx, e.x + r * 0.35, e.y - r * 0.1, r * 0.28, '#1c1828');
        disc(ctx, e.x - r * 0.35 + Math.cos(e.face) * 1.5, e.y - r * 0.1 + Math.sin(e.face) * 1.5, r * 0.1, '#ff7a8a'); disc(ctx, e.x + r * 0.35 + Math.cos(e.face) * 1.5, e.y - r * 0.1 + Math.sin(e.face) * 1.5, r * 0.1, '#ff7a8a');
        ctx.fillStyle = '#1c1828'; ctx.fillRect(e.x - 1, e.y + r * 0.1, 2, 4);
      },
      bat: function (ctx, e, env) {                     // a bat: two wings that flap, a small body
        var c = flash(e, e.def.color), r = e.w * 0.5, f = Math.sin(e.t * 22) * 0.5;
        ctx.save(); ctx.translate(e.x, e.y); ctx.rotate(e.face);
        ctx.fillStyle = c;
        for (var s = -1; s <= 1; s += 2) { ctx.save(); ctx.rotate(s * (1.2 + f * 0.5)); ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(r * 0.2, r * 1.5); ctx.lineTo(-r * 0.7, r * 1.0); ctx.closePath(); ctx.fill(); ctx.restore(); }
        disc(ctx, 0, 0, r * 0.65, c); disc(ctx, r * 0.3, -2, 1.5, '#ffe27a'); disc(ctx, r * 0.3, 2, 1.5, '#ffe27a');
        ctx.restore();
      },
      archer: function (ctx, e, env) {                  // a hooded skeleton with a bow along its aim
        var r = e.w * 0.5, c = flash(e, e.def.color);
        if (e.state === 'aim') aimLine(ctx, e, Math.min(1, e.stateT / e.def.chargeS), 320, env.pal('enemyBolt'));
        shadow(ctx, e.x, e.y + 3, e.w);
        disc(ctx, e.x, e.y, r, c); disc(ctx, e.x, e.y, r * 0.55, '#1c1828'); disc(ctx, e.x + Math.cos(e.face) * 3, e.y + Math.sin(e.face) * 3, r * 0.28, '#f4efe0');
        ctx.save(); ctx.translate(e.x, e.y); ctx.rotate(e.face); ctx.strokeStyle = '#3a2a1a'; ctx.lineWidth = 3; ctx.beginPath(); ctx.arc(r * 0.6, 0, r * 0.9, -1.1, 1.1); ctx.stroke();
        ctx.strokeStyle = '#e8e0d0'; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(r * 0.6 + Math.cos(-1.1) * r * 0.9, Math.sin(-1.1) * r * 0.9); ctx.lineTo(r * 0.6 + Math.cos(1.1) * r * 0.9, Math.sin(1.1) * r * 0.9); ctx.stroke(); ctx.restore();
      },
      ram: function (ctx, e, env) {                     // a horned brute: telegraphs, charges, then is stunned
        var r = e.w * 0.5, c = flash(e, e.state === 'stun' ? '#9aa4b8' : e.def.color);
        if (e.state === 'wind') aimLine(ctx, e, Math.min(1, e.stateT / e.def.windS), 220, '#ffd166');
        shadow(ctx, e.x, e.y + 3, e.w);
        ctx.save(); ctx.translate(e.x, e.y); ctx.rotate(e.face);
        disc(ctx, 0, 0, r, c);
        ctx.fillStyle = '#e8e0d0'; ctx.beginPath(); ctx.moveTo(r * 0.3, -r * 0.7); ctx.lineTo(r * 1.3, -r * 0.35); ctx.lineTo(r * 0.5, -r * 0.2); ctx.fill();
        ctx.beginPath(); ctx.moveTo(r * 0.3, r * 0.7); ctx.lineTo(r * 1.3, r * 0.35); ctx.lineTo(r * 0.5, r * 0.2); ctx.fill();
        disc(ctx, r * 0.35, 0, 2.5, e.state === 'wind' ? '#ffd166' : '#ffffff');
        ctx.restore();
        if (e.state === 'stun') for (var i = 0; i < 3; i++) disc(ctx, e.x + Math.cos(e.t * 6 + i * 2.1) * 12, e.y - r - 4 + Math.sin(e.t * 6 + i * 2.1) * 3, 2.2, '#ffd166');
      },
      totem: function (ctx, e, env) {                   // a carved pillar that spits rings of shots
        var r = e.w * 0.5, c = flash(e, e.def.color);
        shadow(ctx, e.x, e.y + 3, e.w);
        ctx.fillStyle = '#1c1828'; ctx.fillRect(e.x - r, e.y - r, e.w, e.h);
        ctx.fillStyle = c; ctx.fillRect(e.x - r + 3, e.y - r + 3, e.w - 6, e.h - 6);
        ctx.fillStyle = 'rgba(0,0,0,0.25)'; ctx.fillRect(e.x - r + 3, e.y - 1, e.w - 6, 2);
        disc(ctx, e.x, e.y - r * 0.35, r * 0.28, e.state === 'aim' ? '#ffffff' : env.pal('enemyBolt'));
        ctx.fillStyle = '#1c1828'; ctx.fillRect(e.x - r * 0.4, e.y + r * 0.2, r * 0.8, 4);
      }
    },

    boss: function (ctx, b, env) {                      // the Bone Abbot: a big pale skull in a ring of rib bones
      var r = Math.max(b.w, b.h) * 0.5, col = b.hurtT > 0 ? '#ffffff' : (b.color || env.pal('boss')), i;
      if (b.dead) { ctx.save(); ctx.globalAlpha = Math.max(0, 1 - b.stateT * 1.2); disc(ctx, b.x, b.y, r * (1 + b.stateT), col); ctx.restore(); return; }
      shadow(ctx, b.x, b.y + 6, b.w * 1.1);
      if (b.state === 'attack' && b.atk && b.atk.move && !b.dashSet) aimLine(ctx, { x: b.x, y: b.y, face: b.face }, Math.min(1, b.atkT / Math.max(0.1, b.atk.move.from || 0.5)), 420, '#ffd166');
      ctx.save(); ctx.translate(b.x, b.y);
      var k = 1 + Math.sin(b.t * 3) * 0.025;
      ctx.fillStyle = col;
      for (i = 0; i < 8; i++) { var a = (i / 8) * TAU + b.t * 0.4; ctx.save(); ctx.rotate(a); ctx.fillRect(r * 0.85, -3, r * 0.3, 6); ctx.restore(); }
      disc(ctx, 0, 0, r * 0.85 * k, col); ctx.fillRect(-r * 0.35, r * 0.5, r * 0.7, r * 0.4);
      disc(ctx, -r * 0.3, -r * 0.1, r * 0.2, '#1c1828'); disc(ctx, r * 0.3, -r * 0.1, r * 0.2, '#1c1828');
      disc(ctx, -r * 0.3 + Math.cos(b.face) * 3, -r * 0.1 + Math.sin(b.face) * 3, r * 0.07, '#ffd24a'); disc(ctx, r * 0.3 + Math.cos(b.face) * 3, -r * 0.1 + Math.sin(b.face) * 3, r * 0.07, '#ffd24a');
      ctx.fillStyle = '#1c1828'; for (i = -2; i <= 2; i++) ctx.fillRect(i * r * 0.12 - 1, r * 0.55, 2, r * 0.3);
      if (!b.hittable) ring(ctx, 0, 0, r + 6 + Math.sin(b.t * 12) * 2, 'rgba(180,200,255,0.8)', 4);
      ctx.restore();
    },

    // ---- pickups, upgrade pedestals and HUD pieces
    pickup: function (ctx, k, env) {
      var P = env.pal, bob = Math.sin(k.t * 5 + k.seed * 6) * 2, y = k.y + bob;
      if (k.kind === 'heart') art.heart(ctx, k.x, y, true, false, env);
      else if (k.kind === 'upgrade') {                  // a stone pedestal with a floating gem
        ctx.fillStyle = '#1c1828'; ctx.fillRect(k.x - 12, k.y + 6, 24, 8); ctx.fillStyle = '#6a6070'; ctx.fillRect(k.x - 10, k.y + 4, 20, 6);
        ctx.save(); ctx.translate(k.x, y - 4); ctx.rotate(k.t * 2); ctx.fillStyle = P('accent2'); ctx.fillRect(-7, -7, 14, 14); ctx.fillStyle = '#ffffff'; ctx.fillRect(-3, -3, 6, 6); ctx.restore();
      } else { disc(ctx, k.x, y, 6, P('coin')); ring(ctx, k.x, y, 6, '#9a7a1a', 1.5); disc(ctx, k.x - 1.5, y - 1.5, 2, 'rgba(255,255,255,0.7)'); }
    },
    heart: function (ctx, x, y, on, low, env) {
      ctx.save(); ctx.translate(x, y);
      ctx.fillStyle = on ? (low ? '#ff6b6b' : env.pal('heal')) : 'rgba(255,255,255,0.14)'; heartPath(ctx);
      ctx.restore();
    },
    coinIcon: function (ctx, x, y, env) { disc(ctx, x, y, 7, env.pal('coin')); ring(ctx, x, y, 7, '#9a7a1a', 1.5); disc(ctx, x - 2, y - 2, 2, 'rgba(255,255,255,0.7)'); },
    upgradeIcon: function (ctx, up, x, y, env) {        // a card picture: the upgrade's colour as a candle flame in a ring
      var c = up.color || env.pal('accent2');
      ctx.save(); ctx.translate(x, y);
      disc(ctx, 0, 0, 26, rgba(c, 0.22)); ring(ctx, 0, 0, 26, rgba(c, 0.6), 2);
      ctx.fillStyle = c; ctx.beginPath(); ctx.moveTo(0, -18); ctx.bezierCurveTo(14, -2, 12, 14, 0, 16); ctx.bezierCurveTo(-12, 14, -14, -2, 0, -18); ctx.fill();
      ctx.fillStyle = 'rgba(255,255,255,0.65)'; ctx.beginPath(); ctx.ellipse(0, 6, 4, 7, 0, 0, TAU); ctx.fill();
      ctx.restore();
    }
  };
  Forge.content.art = art;
})();

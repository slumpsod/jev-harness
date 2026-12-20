/* TINY TOWER art: blocky shapes. The kit has no default art: everything the game shows is drawn here. */
"use strict";
Forge.content.art = {
  solid: function (ctx, r, env) {
    var P = env.pal;
    if (r.kind === 'wall') { ctx.fillStyle = '#2a1808'; ctx.fillRect(r.x, r.y, r.w, r.h); return; }
    if (r.oneWay) { ctx.fillStyle = '#f0c070'; ctx.fillRect(r.x, r.y, r.w, 12); ctx.fillStyle = '#a06820'; ctx.fillRect(r.x, r.y + 10, r.w, 3); return; }
    ctx.fillStyle = P('ground'); ctx.fillRect(r.x, r.y, r.w, r.h);
    ctx.fillStyle = P('groundDark');
    for (var y = r.y; y < r.y + Math.min(r.h, 240); y += 20) {
      ctx.fillRect(r.x, y, r.w, 2);
      for (var x = r.x + ((y / 20) % 2 ? 0 : 20); x < r.x + r.w; x += 40) ctx.fillRect(x, y, 2, 20);
    }
    ctx.fillStyle = P('crust'); ctx.fillRect(r.x, r.y, r.w, 8);
    ctx.fillStyle = '#3a9c4c'; for (var gx = r.x + 6; gx < r.x + r.w; gx += 14) ctx.fillRect(gx, r.y + 8, 6, 5);
  },
  backdrop: function (ctx, level, env) {
    var th = level.theme || {}, i;
    var g = ctx.createLinearGradient(0, 0, 0, VH); g.addColorStop(0, th.skyTop); g.addColorStop(1, th.skyBot);
    ctx.fillStyle = g; ctx.fillRect(0, 0, VW, VH);
    var cam = Forge.Cam;
    ctx.fillStyle = 'rgba(255,255,255,0.8)';       // chunky clouds
    for (i = 0; i < 8; i++) {
      var cx = ((i * 330 - cam.x * 0.15) % 2640 + 2640) % 2640 - 200, cy = 50 + (i % 3) * 55;
      ctx.fillRect(cx, cy, 120, 24); ctx.fillRect(cx + 20, cy - 16, 70, 18);
    }
    var layers = [[th.far, 0.3, 300, 80], [th.mid, 0.5, 360, 60], [th.near, 0.7, 420, 50]];
    for (var l = 0; l < layers.length; l++) {      // stepped hills
      ctx.fillStyle = layers[l][0];
      for (var x = -80; x < VW + 80; x += 40) {
        var wx = x + cam.x * layers[l][1], h = 40 + hash1(Math.floor(wx / 40) + l * 17) * layers[l][3];
        var sx = x - (cam.x * layers[l][1]) % 40;
        ctx.fillRect(sx, layers[l][2] - h + 100 - cam.y * 0.1, 41, VH);
      }
    }
  },
  player: function (ctx, p, env) {
    var cx = p.x + p.w / 2, by = p.y + p.h, blink = (p.invuln > 0 && !p.dead && Math.floor(env.t * 20) % 2) ? 0.4 : 1;
    ctx.save(); ctx.globalAlpha = blink; ctx.translate(cx, by); ctx.scale(p.face * p.sx, p.sy);
    var step = p.onGround && Math.abs(p.vx) > 20 ? Math.sin(p.runPhase * 2) * 3 : 0;
    ctx.fillStyle = '#7a1f1f'; ctx.fillRect(-9, -8, 7, 8 + step * 0.3); ctx.fillRect(2, -8, 7, 8 - step * 0.3);
    ctx.fillStyle = p.hurtT > 0 ? '#fff' : '#ff5a5a'; ctx.fillRect(-12, -p.h + 4, 24, p.h - 12);
    ctx.fillStyle = '#ffd0a0'; ctx.fillRect(-9, -p.h + 8, 18, 12);
    ctx.fillStyle = '#222'; ctx.fillRect(2, -p.h + 12, 3, 5); ctx.fillRect(-4, -p.h + 12, 3, 5);
    if (p.attackT > 0) { ctx.fillStyle = '#fff'; ctx.fillRect(12, -p.h * 0.6, 30, 8); ctx.fillStyle = '#ffd24a'; ctx.fillRect(34, -p.h * 0.6 - 3, 8, 14); }
    ctx.restore();
  },
  boss: function (ctx, b, env) {
    var cx = b.x + b.w / 2, by = b.y + b.h, hurt = b.hurtT > 0, sq = (b.state === 'stomp' || b.state === 'stunned') ? 0.9 : 1;
    ctx.save(); ctx.translate(cx, by); ctx.scale(b.face || 1, sq);
    ctx.fillStyle = hurt ? '#fff' : '#6fd28f';
    ctx.fillRect(-b.w / 2, -b.h * 0.8, b.w, b.h * 0.8); ctx.fillRect(-b.w / 2 + 10, -b.h, b.w - 20, b.h * 0.2);
    ctx.fillStyle = '#ffd24a'; ctx.fillRect(-30, -b.h - 18, 60, 18);                        // crown
    for (var i = 0; i < 3; i++) ctx.fillRect(-30 + i * 24, -b.h - 30, 12, 14);
    var eo = b.state === 'sleep' ? 2 : 14;
    ctx.fillStyle = '#fff'; ctx.fillRect(10, -b.h * 0.7, 22, eo); ctx.fillRect(-30, -b.h * 0.7, 22, eo);
    ctx.fillStyle = b.exposed ? '#e03030' : '#222'; ctx.fillRect(20, -b.h * 0.7, 8, Math.min(eo, 10)); ctx.fillRect(-20, -b.h * 0.7, 8, Math.min(eo, 10));
    ctx.restore();
  }
};

// ---- the rest of Tiny Tower's pieces, in the same chunky style
(function (A) {
  var px = function (ctx, c, x, y, w, h) { ctx.fillStyle = c; ctx.fillRect(Math.round(x), Math.round(y), w, h); };
  function face(ctx, x, y, dir) { px(ctx, '#fff', x - 6 + dir * 2, y, 5, 5); px(ctx, '#fff', x + 2 + dir * 2, y, 5, 5);
    px(ctx, '#222', x - 4 + dir * 3, y + 1, 2, 3); px(ctx, '#222', x + 4 + dir * 3, y + 1, 2, 3); }
  A.hazard = function (ctx, r, env) {
    for (var x = r.x; x < r.x + r.w; x += 16) { ctx.fillStyle = '#d0d0d8'; ctx.beginPath(); ctx.moveTo(x, r.y + r.h); ctx.lineTo(x + 8, r.y); ctx.lineTo(x + 16, r.y + r.h); ctx.fill();
      px(ctx, '#8a8a96', x + 7, r.y + r.h - 6, 2, 6); }
  };
  A.enemies = {
    slime: function (ctx, e) { var f = e.hurtT > 0, sq = 1 + Math.sin(e.anim * 10) * 0.08, h = e.h * sq;
      px(ctx, f ? '#fff' : '#6fd28f', e.x, e.y + e.h - h, e.w, h); px(ctx, '#3f9a5c', e.x, e.y + e.h - 4, e.w, 4); face(ctx, e.x + e.w / 2, e.y + e.h - h + 6, e.dir); },
    bat: function (ctx, e) { var f = e.hurtT > 0, fl = Math.sin(e.anim * 16) > 0 ? -6 : 4, cx = e.x + e.w / 2, cy = e.y + e.h / 2;
      px(ctx, f ? '#fff' : '#5a3f9a', cx - 20, cy + fl, 14, 6); px(ctx, f ? '#fff' : '#5a3f9a', cx + 6, cy + fl, 14, 6);
      px(ctx, f ? '#fff' : '#8a6fd2', cx - 8, cy - 7, 16, 14); px(ctx, '#ffd24a', cx - 5, cy - 3, 3, 3); px(ctx, '#ffd24a', cx + 2, cy - 3, 3, 3); },
    turret: function (ctx, e) { var f = e.hurtT > 0, dir = e.dir || 1;
      px(ctx, '#5a3a20', e.x - 2, e.y + e.h - 10, e.w + 4, 10); px(ctx, f ? '#fff' : '#d28a4a', e.x + 2, e.y + 6, e.w - 4, e.h - 14);
      px(ctx, '#2a1808', dir > 0 ? e.x + e.w - 4 : e.x - 10, e.y + 12, 14, 7); px(ctx, e.chargeT > 0 ? '#ff4a4a' : '#ffd24a', e.x + e.w / 2 - 3, e.y + 12, 6, 6); },
    boar: function (ctx, e) { var f = e.hurtT > 0, d = e.dir || 1, cx = e.x + e.w / 2;
      px(ctx, f ? '#fff' : '#c0507a', e.x, e.y + 4, e.w, e.h - 10); px(ctx, '#7a2a4a', e.x + 4, e.y + e.h - 6, 7, 6); px(ctx, '#7a2a4a', e.x + e.w - 11, e.y + e.h - 6, 7, 6);
      px(ctx, '#fff0d0', d > 0 ? e.x + e.w - 2 : e.x - 6, e.y + 12, 8, 4); px(ctx, '#222', cx + d * 10, e.y + 9, 3, 3); },
    frog: function (ctx, e) { var f = e.hurtT > 0, air = !e.onGround;
      px(ctx, f ? '#fff' : '#4ab0d2', e.x, e.y + (air ? 0 : 6), e.w, e.h - (air ? 4 : 6)); px(ctx, '#2a7a9a', e.x - 3, e.y + e.h - 5, 8, 5); px(ctx, '#2a7a9a', e.x + e.w - 5, e.y + e.h - 5, 8, 5);
      px(ctx, '#fff', e.x + 3, e.y + (air ? -3 : 3), 6, 6); px(ctx, '#fff', e.x + e.w - 9, e.y + (air ? -3 : 3), 6, 6); }
  };
  A.pickup = function (ctx, pk, env) { var b = Math.round(Math.sin(env.t * 4 + (pk.seed || 0)) * 3);
    if (pk.kind === 'heal') { px(ctx, '#ff5a7a', pk.x - 8, pk.y - 4 + b, 6, 6); px(ctx, '#ff5a7a', pk.x + 2, pk.y - 4 + b, 6, 6); px(ctx, '#ff5a7a', pk.x - 6, pk.y + b, 12, 6); px(ctx, '#ff5a7a', pk.x - 2, pk.y + 6 + b, 4, 3); return; }
    var w = Math.abs(Math.cos(env.t * 3 + (pk.seed || 0))) * 10 + 2; px(ctx, '#ffd24a', pk.x - w / 2, pk.y - 8 + b, w, 16); px(ctx, '#a07a10', pk.x - w / 2, pk.y + 6 + b, w, 2); };
  A.checkpoint = function (ctx, c, env) { px(ctx, '#6a4a2a', c.x - 2, c.y - 56, 4, 56);
    px(ctx, c.active ? '#4ad27a' : '#d0d0d0', c.x + 2, c.y - 56 + (c.active ? Math.round(Math.sin(env.t * 6) * 2) : 0), 26, 16); };
  A.exit = function (ctx, ex, env) { var y = ex.y - 30; px(ctx, '#5a3a20', ex.x - 24, y - 34, 48, 64); px(ctx, ex.open ? '#ffe08a' : '#2a1808', ex.x - 18, y - 28, 36, 58);
    if (ex.open) px(ctx, 'rgba(255,255,255,' + (0.3 + 0.2 * Math.sin(env.t * 5)) + ')', ex.x - 18, y - 28, 36, 58); px(ctx, '#ffd24a', ex.x + 10, y, 4, 4); };
  A.projectile = function (ctx, b) { var r = Math.max(4, num(b.size, 6)); px(ctx, '#ffb040', b.x - r, b.y - r, r * 2, r * 2); px(ctx, '#fff0b0', b.x - r / 2, b.y - r / 2, r, r); };
  A.wave = function (ctx, w) { ctx.save(); ctx.globalAlpha = 0.4 + 0.6 * clamp(w.life / w.maxLife, 0, 1); px(ctx, '#6fd28f', w.x - 14, w.y - 30, 28, 38); px(ctx, '#3f9a5c', w.x - 14, w.y + 2, 28, 6); ctx.restore(); };
  A.pillar = function (ctx, td, env) { if (td.phase === 'tele') { px(ctx, Math.sin(env.t * 22) > 0 ? '#ff4a4a' : '#802020', td.x - 14, td.y - 3, 28, 3); return; }
    var h = 78 * num(td.risen, 1); px(ctx, '#2a1808', td.x - 12, td.y - h, 24, h + 4); px(ctx, '#6fd28f', td.x - 12, td.y - h, 24, 6); };
  A.debris = function (ctx, d) { ctx.save(); ctx.translate(d.x, d.y); ctx.rotate(num(d.rot, 0)); px(ctx, '#a06820', -d.size / 2, -d.size / 2, d.size, d.size); ctx.restore(); };
  A.heart = function (ctx, x, y, on, low) { var c = on ? (low ? '#ff3a3a' : '#ff5a7a') : 'rgba(255,255,255,0.18)';
    px(ctx, c, x - 8, y - 6, 6, 6); px(ctx, c, x + 2, y - 6, 6, 6); px(ctx, c, x - 8, y - 2, 16, 6); px(ctx, c, x - 4, y + 4, 8, 4); };
  A.coinIcon = function (ctx, x, y) { px(ctx, '#ffd24a', x - 6, y - 8, 12, 16); px(ctx, '#a07a10', x - 2, y - 4, 4, 8); };
})(Forge.content.art);

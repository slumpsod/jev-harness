/* TINY TOWER art: blocky shapes. Anything not listed here uses the kit's defaults. */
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

/* ============================================================
   FORGE top-down kit - screens.js
   Menus (title, settings, key remapping, how to play, pause, upgrade
   choice, game over with run stats, victory), the HUD with the
   minimap, and all drawing. Every screen can be reached and left with
   the keyboard (rule 7): arrows / W S move, Enter / Space confirm,
   Esc goes back. Text is drawn once at 960x540 (rule 4).
   ============================================================ */
"use strict";

(function () {
  var G = Forge.Game;
  var T = function (k, d) { var t = Forge.cfg('text', {}); return t[k] === undefined ? d : t[k]; };
  var P = function (k) { return Forge.pal(k); };

  // ---------------------------------------------------------------- menus
  G.layout = function (n, top, bottom, maxGap) {
    var gap = n > 1 ? Math.min(maxGap || 46, (bottom - top) / (n - 1)) : 0;
    return { y: top, gap: gap };
  };

  G.menuTitle = function () {
    var self = this, items = [];
    items.push({ label: T('start', 'START RUN'), fn: function () { self.beginRun(0); } });
    items.push({ label: T('settings', 'SETTINGS'), fn: function () { self.returnTo = 'title'; self.setScreen('settings'); } });
    items.push({ label: T('howto', 'HOW TO PLAY'), fn: function () { self.returnTo = 'title'; self.setScreen('howto'); } });
    this.menu = { items: items, idx: 0, x: VW / 2, y: 340, gap: 46, w: 520, h: 34 };
  };

  G.menuSettings = function (idx) {
    var self = this, d = Forge.Save.data, items = [];
    var vol = function (key, label, play) {
      return { label: label, bar: d[key], adj: function (dir) {
        var v = Math.round((d[key] + dir * 0.1) * 10) / 10;
        if (v > 1.001) v = 0; if (v < 0) v = 1;
        d[key] = clamp(v, 0, 1); Forge.Audio.setVolumes(d.music, d.sfx); if (play) Forge.Audio.sfx('pick');
        Forge.Save.write(); self.menuSettings(self.menu.idx);
      } };
    };
    items.push(vol('music', 'MUSIC', false));
    items.push(vol('sfx', 'SOUND', true));
    var shakeName = function (v) { return v >= 1 ? 'FULL' : (v > 0 ? 'LOW' : 'OFF'); };
    items.push({ label: 'SCREEN SHAKE', value: shakeName(d.shake), adj: function (dir) {
      var steps = [0, 0.5, 1], i = steps.indexOf(d.shake); if (i < 0) i = 2;
      d.shake = steps[(i + (dir || 1) + 3) % 3]; Forge.Save.write(); Forge.Audio.sfx('ui'); Forge.Cam.shake(6); self.menuSettings(self.menu.idx);
    } });
    items.push({ label: 'CONTROLS', value: 'REMAP KEYS', fn: function () { self.setScreen('controls'); } });
    items.push({ label: 'RESET BEST RUN', fn: function () { Forge.Save.reset(); Forge.Audio.setVolumes(Forge.Save.data.music, Forge.Save.data.sfx); Forge.Audio.sfx('uiBig'); self.setScreen('settings'); } });
    items.push({ label: 'BACK', fn: function () { self.leaveSettings(); } });
    var L = this.layout(items.length, 230, 440, 44);
    this.menu = { items: items, idx: idx || 0, x: VW / 2, y: L.y, gap: L.gap, w: 560, h: 32, form: true, back: function () { self.leaveSettings(); } };
  };
  G.leaveSettings = function () { this.setScreen(this.returnTo === 'paused' ? 'paused' : 'title'); };

  var ACTION_LABELS = { left: 'MOVE LEFT', right: 'MOVE RIGHT', up: 'MOVE UP', down: 'MOVE DOWN', aimLeft: 'SHOOT LEFT', aimRight: 'SHOOT RIGHT',
    aimUp: 'SHOOT UP', aimDown: 'SHOOT DOWN', attack: 'SHOOT (AT THE MOUSE)', dash: 'DASH', pause: 'PAUSE' };
  G.menuControls = function (idx, listening) {
    var self = this, In = Forge.Input, items = [], abil = Forge.cfg('abilities', {});
    In.ACTIONS.forEach(function (a) {
      if (a === 'dash' && abil.dash === false) return;
      items.push({ label: ACTION_LABELS[a] || a.toUpperCase(), value: listening === a ? 'PRESS A KEY  (ESC cancels)' : In.keysLabel(a),
        fn: function () {
          var at = self.menu.idx;
          self.menuControls(at, a);
          In.capture = function (code) {
            if (code !== 'Escape') {
              In.rebind(a, code);
              Forge.Save.data.keys = JSON.parse(JSON.stringify(In.bindings)); Forge.Save.write();
              Forge.Audio.sfx('uiBig');
            }
            if (self.screen === 'controls') self.menuControls(at);
          };
        } });
    });
    items.push({ label: 'RESET CONTROLS', fn: function () {
      In.resetBindings(); Forge.Save.data.keys = null; Forge.Save.write(); Forge.Audio.sfx('uiBig'); self.menuControls(self.menu.idx);
    } });
    items.push({ label: 'BACK', fn: function () { self.setScreen('settings'); } });
    var L = this.layout(items.length, 196, 480, 30);
    this.menu = { items: items, idx: idx || 0, x: VW / 2, y: L.y, gap: L.gap, w: 640, h: Math.min(28, L.gap), form: true, back: function () { self.setScreen('settings'); } };
  };

  G.menuHowto = function () {
    var self = this;
    this.menu = { items: [{ label: 'BACK', fn: function () { self.leaveSettings(); } }], idx: 0, x: VW / 2, y: 490, gap: 40, w: 300, h: 30, back: function () { self.leaveSettings(); } };
  };

  G.menuPause = function () {
    var self = this;
    var items = [
      { label: 'RESUME', fn: function () { self.resume(); } },
      { label: 'RESTART RUN', fn: function () { self.retry(); } },
      { label: 'SETTINGS', fn: function () { self.returnTo = 'paused'; self.setScreen('settings'); } },
      { label: 'HOW TO PLAY', fn: function () { self.returnTo = 'paused'; self.setScreen('howto'); } },
      { label: 'QUIT TO TITLE', fn: function () { self.quitToTitle(); } }
    ];
    this.menu = { items: items, idx: 0, x: VW / 2, y: 290, gap: 42, w: 460, h: 32, back: function () { self.resume(); } };
  };

  G.menuGameOver = function () {
    var self = this;
    var items = [
      { label: 'TRY AGAIN', fn: function () { self.retry(); } },
      { label: 'QUIT TO TITLE', fn: function () { self.quitToTitle(); } }
    ];
    this.menu = { items: items, idx: 0, x: VW / 2, y: 468, gap: 40, w: 420, h: 32 };
  };

  G.menuVictory = function () {
    var self = this;
    var items = [
      { label: 'PLAY AGAIN', fn: function () { self.beginRun(0); } },
      { label: 'QUIT TO TITLE', fn: function () { self.quitToTitle(); } }
    ];
    this.menu = { items: items, idx: 0, x: VW / 2, y: 468, gap: 40, w: 420, h: 32 };
  };

  // ---------------------------------------------------------------- menu navigation
  G.nav = function () {
    var m = this.menu, In = Forge.Input;
    if (!m || !m.items || !m.items.length || Forge.Fade.busyOut() || In.capture) return;
    var n = m.items.length, i, j, cur = m.items[m.idx];
    if (In.menuPressed('down')) {
      for (i = 1; i <= n; i++) { j = (m.idx + i) % n; if (m.items[j].enabled !== false) { m.idx = j; Forge.Audio.sfx('ui'); break; } }
    } else if (In.menuPressed('up')) {
      for (i = 1; i <= n; i++) { j = (m.idx - i + n * 2) % n; if (m.items[j].enabled !== false) { m.idx = j; Forge.Audio.sfx('ui'); break; } }
    } else if (In.menuPressed('right') && cur && cur.adj) { cur.adj(1); }
    else if (In.menuPressed('left') && cur && cur.adj) { cur.adj(-1); }
    else if (In.menuPressed('confirm')) {
      if (cur && cur.enabled !== false) {
        if (cur.adj) { cur.adj(1); Forge.Audio.sfx('ui'); }
        else { Forge.Audio.sfx('uiBig'); cur.fn(); }
      }
    } else if (In.menuPressed('back') && m.back) { Forge.Audio.sfx('ui'); m.back(); }
  };

  // ---------------------------------------------------------------- render
  G.render = function (dt) {
    var ctx = this.ctx, A = Forge.Actors;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, VW, VH);
    ctx.imageSmoothingEnabled = true;
    var env = this.makeEnv();
    var inWorld = (this.state === 'playing' || this.state === 'paused' || this.state === 'gameover' || this.state === 'upgrade') && A.room;
    if (inWorld) this.renderWorld(ctx, env);
    else this.renderMenuBg(ctx, env);

    switch (this.screen) {
      case 'title': this.drawTitle(ctx, env); break;
      case 'settings': this.drawPanel(ctx, 'SETTINGS', 'left / right to adjust'); this.drawMenu(ctx); this.drawFoot(ctx, 'ESC  back'); break;
      case 'controls': this.drawPanel(ctx, 'CONTROLS', 'select a control, press Enter, then press the new key'); this.drawMenu(ctx); this.drawFoot(ctx, 'ESC  back'); break;
      case 'howto': this.drawHowto(ctx); break;
      case 'paused': this.drawPaused(ctx); break;
      case 'upgrade': this.drawUpgrade(ctx, env); break;
      case 'gameover': this.drawGameOver(ctx); break;
      case 'victory': this.drawVictory(ctx); break;
    }
    if (inWorld && this.state !== 'gameover' && this.state !== 'upgrade') this.drawHUD(ctx, env);
    if (this.state === 'playing' && this.cardText) this.drawCard(ctx);
    Forge.FX.drawFlash(ctx);
    var sl = num(Forge.cfg('scanlines', 0), 0);
    if (sl > 0) { ctx.save(); ctx.globalAlpha = sl; ctx.fillStyle = '#000'; for (var y = 0; y < VH; y += 3) ctx.fillRect(0, y, VW, 1); ctx.restore(); }
    Forge.Fade.draw(ctx);
  };

  // the room's floor and walls, drawn once into a cache (a game's own `backdrop` is drawn every frame instead)
  G.drawRoomBg = function (ctx, R, env) {
    var art = Forge.art, T = Forge.TILE;
    if (art.backdrop) { try { art.backdrop(ctx, R, env); } catch (e) { Forge.err('art.backdrop: ' + e); ctx.fillStyle = P('floor'); ctx.fillRect(0, 0, VW, VH); } return; }
    if (!R._cache) {
      var c = offscreen(VW, VH), x, y;
      for (y = 0; y < Forge.GH; y++) for (x = 0; x < Forge.GW; x++) {
        var ch = R.tiles ? R.tiles[y][x] : ((x === 0 || y === 0 || x === Forge.GW - 1 || y === Forge.GH - 1) ? '#' : '.');
        try { art.tile(c.x, ch === '#' ? 'wall' : 'floor', x * T, y * T, T, env, R); } catch (e) { Forge.err('art.tile: ' + e); }
      }
      R._cache = c;
    }
    ctx.drawImage(R._cache.c, 0, 0);
  };

  G.renderMenuBg = function (ctx, env) {
    this.drawRoomBg(ctx, this.menuRoom, env);
    ctx.drawImage(this.vignette, 0, 0);
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    for (var i = 0; i < 36; i++) {
      var s = hash1(i * 3.7), x = ((s * VW * 2 + this.t * (8 + s * 22)) % (VW + 60)) - 30, y = hash1(i * 9.1) * VH + Math.sin(this.t * 0.6 + i) * 22;
      ctx.globalAlpha = 0.10 + 0.16 * Math.sin(this.t * 1.4 + i);
      ctx.fillStyle = i % 5 === 0 ? P('accent2') : P('accent');
      ctx.beginPath(); ctx.arc(x, y, 1 + s * 2.4, 0, 6.2832); ctx.fill();
    }
    ctx.restore();
  };

  G.renderWorld = function (ctx, env) {
    var R = Forge.Actors.room, A = Forge.Actors;
    this.drawRoomBg(ctx, R, env);
    ctx.save();
    Forge.Cam.apply(ctx);
    A.draw(ctx, env);
    Forge.FX.draw(ctx);
    ctx.restore();
    var dark = num(R.floor && R.floor.def && R.floor.def.dark, 0);
    if (dark > 0.02) this.drawDarkness(ctx, dark);
    ctx.drawImage(this.vignette, 0, 0);
    var p = A.player;
    if (p && p.hp <= 1 && !p.dead && Forge.cfg('lowHealthPulse', true)) {
      var pulse = 0.18 + 0.12 * Math.sin(this.t * 6);
      ctx.save();
      var g2 = ctx.createRadialGradient(VW / 2, VH / 2, VH * 0.3, VW / 2, VH / 2, VH * 0.75);
      g2.addColorStop(0, 'rgba(0,0,0,0)'); g2.addColorStop(1, 'rgba(190,20,50,' + pulse + ')');
      ctx.fillStyle = g2; ctx.fillRect(0, 0, VW, VH); ctx.restore();
    }
  };

  // dark floors (`dark` 0..0.9 on the floor): the room is dim, with light around the player, bolts and the boss
  G.drawDarkness = function (ctx, dark) {
    var d = this.darkCanvas, dx = d.x, A = Forge.Actors, i;
    dx.setTransform(1, 0, 0, 1, 0, 0); dx.globalCompositeOperation = 'source-over'; dx.clearRect(0, 0, VW, VH);
    dx.fillStyle = Forge.cfg('darkColor', 'rgba(1,3,9,') + clamp(dark, 0, 0.92) + ')'; dx.fillRect(0, 0, VW, VH);
    dx.globalCompositeOperation = 'destination-out';
    function hole(x, y, r, s) {
      var g = dx.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, 'rgba(0,0,0,' + s + ')'); g.addColorStop(0.55, 'rgba(0,0,0,' + (s * 0.55) + ')'); g.addColorStop(1, 'rgba(0,0,0,0)');
      dx.fillStyle = g; dx.beginPath(); dx.arc(x, y, r, 0, 6.2832); dx.fill();
    }
    var p = A.player;
    if (p) hole(p.x, p.y, 200 * (1 + Math.sin(this.t * 9) * 0.02), 1);
    for (i = 0; i < A.bolts.length; i++) hole(A.bolts[i].x, A.bolts[i].y, 60, 0.7);
    for (i = 0; i < A.bullets.length; i++) hole(A.bullets[i].x, A.bullets[i].y, 40, 0.5);
    for (i = 0; i < A.pickups.length; i++) hole(A.pickups[i].x, A.pickups[i].y, 50, 0.8);
    for (i = 0; i < A.enemies.length; i++) if (!A.enemies[i].dead) hole(A.enemies[i].x, A.enemies[i].y, 46, 0.6);
    if (A.boss) hole(A.boss.x, A.boss.y, 230, 0.9);
    if (A.room.portal) hole(A.room.portal.x, A.room.portal.y, 120, 0.9);
    for (var k in A.room.doorTiles) { var dt = A.room.doorTiles[k]; hole((dt[0][0] + dt[1][0] + 1) * Forge.TILE / 2, (dt[0][1] + dt[1][1] + 1) * Forge.TILE / 2, 70, 0.7); }
    dx.globalCompositeOperation = 'source-over';
    ctx.drawImage(d.c, 0, 0);
  };

  // ---------------------------------------------------------------- HUD
  G.drawHUD = function (ctx, env) {
    var A = Forge.Actors, p = A.player, R = A.room, art = Forge.art, i;
    if (!p || !R) return;
    for (i = 0; i < p.maxHp; i++) art.heart(ctx, 26 + (i % 10) * 28, 30 + Math.floor(i / 10) * 26, i < p.hp, p.hp <= 1 && i < p.hp, env);
    var row = Math.floor((p.maxHp - 1) / 10) * 26;
    if (Forge.cfg('abilities', {}).dash !== false) {
      var F = Forge.FEEL, ready = p.dashCd <= 0;
      ctx.save(); ctx.translate(28, 62 + row);
      ctx.strokeStyle = ready ? rgba(P('accent'), 0.95) : 'rgba(120,150,170,0.35)'; ctx.lineWidth = 3;
      var frac = p.dashCd > 0 ? 1 - clamp(p.dashCd / (F.dashCdMs / 1000 * p.st.dashCd), 0, 1) : 1;
      ctx.beginPath(); ctx.arc(0, 0, 9, -Math.PI / 2, -Math.PI / 2 + frac * 6.2832); ctx.stroke();
      ctx.fillStyle = ready ? P('accent') : 'rgba(120,150,170,0.5)';
      ctx.beginPath(); ctx.moveTo(-3, -4); ctx.lineTo(4, 0); ctx.lineTo(-3, 4); ctx.closePath(); ctx.fill();
      txt(ctx, 'DASH', 18, 4, { size: 10, col: ready ? rgba(P('accent'), 0.9) : 'rgba(150,175,190,0.5)', spacing: 2 });
      ctx.restore();
    }
    ctx.save();
    art.coinIcon(ctx, VW - 150, 30, env);
    txt(ctx, String(p.gold), VW - 134, 36, { size: 18, col: P('ink'), weight: '700' });
    txt(ctx, T('score', 'SCORE') + '  ' + this.stats.score, VW - 26, 36, { size: 13, col: rgba(P('accent'), 0.85), align: 'right', spacing: 1 });
    ctx.restore();
    this.drawMinimap(ctx);
    var f = A.floor;
    txt(ctx, f.name + '   ' + T('roomWord', 'ROOM') + ' ' + (R.id + 1) + '/' + f.rooms.length, 20, VH - 16, { size: 12, col: 'rgba(200,220,230,0.55)', spacing: 2 });
    if (!R.cleared && R.alive > 0 && !A.boss) txt(ctx, T('enemiesWord', 'ENEMIES') + '  ' + R.alive, VW / 2, VH - 16, { size: 14, col: rgba(P('danger'), 0.85), align: 'center', spacing: 3, weight: '700' });
    else if (R.cleared && R.doors && R.kind !== 'boss' && !R.portal && !A.boss) txt(ctx, T('exitHint', 'THE DOORS ARE OPEN'), VW / 2, VH - 16, { size: 12, col: rgba(P('door'), 0.7), align: 'center', spacing: 3 });
    if (R.portal) txt(ctx, T('portalHint', 'STEP INTO THE LIGHT'), VW / 2, VH - 16, { size: 13, col: rgba(P('accent2'), 0.9), align: 'center', spacing: 3, weight: '700' });

    var b = A.boss;
    if (b && this.state === 'playing') {
      var bw = 520, bx = (VW - bw) / 2, by = 26, a = clamp(this.bossBarT += this.dt, 0, 1), bc = P('bossBar');
      ctx.save(); ctx.globalAlpha = a;
      txt(ctx, b.name, VW / 2, by - 6, { size: 15, col: P('ink'), align: 'center', spacing: 5, weight: '700' });
      ctx.fillStyle = 'rgba(6,10,16,0.75)'; ctx.fillRect(bx, by, bw, 13);
      ctx.strokeStyle = rgba(bc[0], 0.8); ctx.lineWidth = 1.5; ctx.strokeRect(bx - 1, by - 1, bw + 2, 15);
      var fr = clamp(b.hp / b.maxHp, 0, 1), g3 = ctx.createLinearGradient(bx, 0, bx + bw, 0);
      g3.addColorStop(0, bc[0]); g3.addColorStop(0.5, bc[1]); g3.addColorStop(1, bc[2]);
      ctx.fillStyle = g3; ctx.fillRect(bx + 1, by + 1, (bw - 2) * fr, 11);
      var ph = b.data.phases || [];
      ctx.fillStyle = 'rgba(0,0,0,0.6)';
      for (i = 1; i < ph.length; i++) ctx.fillRect(bx + bw * clamp(ph[i].below, 0, 1), by, 2, 13);
      if (b.hurtT > 0) { ctx.fillStyle = 'rgba(255,255,255,' + (b.hurtT * 3) + ')'; ctx.fillRect(bx + 1, by + 1, (bw - 2) * fr, 11); }
      ctx.restore();
    }
    if (this.floorIndex === 0 && this.hintT < 12 && this.state === 'playing' && !this.cardText) {
      var a2 = clamp(12 - this.hintT, 0, 1) * clamp(this.hintT - 0.5, 0, 1), In = Forge.Input;
      var hint = T('hint', null) || (In.keysLabel('up') + In.keysLabel('left') + In.keysLabel('down') + In.keysLabel('right') + ' move     ARROWS or MOUSE aim and shoot     ' + In.keysLabel('dash') + ' dash');
      ctx.save(); ctx.globalAlpha = a2 * 0.85;
      txt(ctx, hint, VW / 2, VH - 44, { size: 14, col: '#cfe6ee', align: 'center', spacing: 1, shadow: 'rgba(0,0,0,0.8)', blur: 4 });
      ctx.restore();
    }
  };

  // the minimap: the rooms of this floor, the ones you have seen, where you are
  G.drawMinimap = function (ctx) {
    var A = Forge.Actors, F = A.floor, R = A.room, cw = 16, ch = 11, gap = 3, i, minx = 9, maxx = -9, miny = 9, maxy = -9;
    for (i = 0; i < F.rooms.length; i++) { var r = F.rooms[i]; minx = Math.min(minx, r.gx); maxx = Math.max(maxx, r.gx); miny = Math.min(miny, r.gy); maxy = Math.max(maxy, r.gy); }
    var w = (maxx - minx + 1) * (cw + gap) - gap, h = (maxy - miny + 1) * (ch + gap) - gap;
    var ox = VW - 24 - w, oy = 54 + 0;
    ctx.save();
    ctx.fillStyle = 'rgba(2,6,10,0.45)'; ctx.fillRect(ox - 6, oy - 6, w + 12, h + 12);
    for (i = 0; i < F.rooms.length; i++) {
      var q = F.rooms[i], seen = q.visited, near = false, d;
      for (d in q.doors) if (F.rooms[q.doors[d].to].visited) near = true;
      if (!seen && !near) continue;
      var x = ox + (q.gx - minx) * (cw + gap), y = oy + (q.gy - miny) * (ch + gap);
      ctx.fillStyle = q === R ? P('accent2') : (q.cleared ? 'rgba(125,255,216,0.55)' : (seen ? 'rgba(255,107,107,0.6)' : 'rgba(150,170,190,0.28)'));
      ctx.fillRect(x, y, cw, ch);
      if (q.kind === 'boss' || q.kind === 'exit') { ctx.fillStyle = '#000'; ctx.fillRect(x + cw / 2 - 2, y + ch / 2 - 2, 4, 4); }
      ctx.fillStyle = 'rgba(180,200,215,0.35)';
      for (d in q.doors) { if (d === 'n') ctx.fillRect(x + cw / 2 - 1, y - 1, 2, 2); if (d === 's') ctx.fillRect(x + cw / 2 - 1, y + ch - 1, 2, 2); if (d === 'e') ctx.fillRect(x + cw - 1, y + ch / 2 - 1, 2, 2); if (d === 'w') ctx.fillRect(x - 1, y + ch / 2 - 1, 2, 2); }
    }
    ctx.restore();
  };

  G.drawCard = function (ctx) {
    var c = this.cardText, t = c.t, d = c.dur, th = (Forge.Actors.floor && Forge.Actors.floor.theme) || {};
    var a = t < 0.5 ? t / 0.5 : (t > d ? clamp(1 - (t - d) / 0.8, 0, 1) : 1);
    if (a <= 0) return;
    ctx.save(); ctx.globalAlpha = a;
    ctx.fillStyle = 'rgba(3,7,12,0.55)'; ctx.fillRect(0, VH * 0.5 - 78, VW, 156);
    ctx.strokeStyle = rgba(th.accent || P('accent'), 0.5); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(0, VH * 0.5 - 78); ctx.lineTo(VW, VH * 0.5 - 78); ctx.moveTo(0, VH * 0.5 + 78); ctx.lineTo(VW, VH * 0.5 + 78); ctx.stroke();
    txt(ctx, c.name, VW / 2, VH * 0.5 - 22, { size: 40, col: P('ink'), align: 'center', spacing: 8, weight: '700', shadow: rgba(th.accent || P('accent'), 0.9), blur: 22 });
    txt(ctx, c.sub, VW / 2, VH * 0.5 + 8, { size: 15, col: rgba(P('accent2'), 0.9), align: 'center', spacing: 3 });
    var lines = (c.intro || '').split('\n');
    for (var i = 0; i < lines.length; i++) {
      var la = clamp((t - 0.6 - i * 0.35) / 0.5, 0, 1);
      ctx.globalAlpha = a * la;
      txt(ctx, lines[i], VW / 2, VH * 0.5 + 38 + i * 20, { size: 14, col: P('text'), align: 'center', spacing: 1 });
    }
    ctx.restore();
  };

  // ---------------------------------------------------------------- screens
  G.drawMenu = function (ctx) {
    var m = this.menu;
    if (!m) return;
    ctx.save();
    for (var i = 0; i < m.items.length; i++) {
      var it = m.items[i], sel = i === m.idx, en = it.enabled !== false, y = m.y + i * m.gap;
      if (sel && en) {
        ctx.save(); ctx.globalCompositeOperation = 'lighter';
        var g = ctx.createLinearGradient(m.x - m.w / 2, 0, m.x + m.w / 2, 0);
        g.addColorStop(0, rgba(P('accent'), 0)); g.addColorStop(0.5, rgba(P('accent'), 0.13)); g.addColorStop(1, rgba(P('accent'), 0));
        ctx.fillStyle = g; ctx.fillRect(m.x - m.w / 2, y - m.h + 6, m.w, m.h);
        ctx.fillStyle = P('accent2');
        var mx = m.x - m.w / 2 - 18 + Math.sin(this.t * 5) * 3;
        ctx.beginPath(); ctx.moveTo(mx, y - 6); ctx.lineTo(mx + 9, y - 1); ctx.lineTo(mx, y + 4); ctx.closePath(); ctx.fill();
        ctx.restore();
      }
      var col = !en ? 'rgba(120,140,155,0.4)' : (sel ? P('ink') : 'rgba(190,215,228,0.8)');
      if (m.form) {
        txt(ctx, it.label, m.x - m.w / 2 + 16, y, { size: sel ? 18 : 16, spacing: 2, weight: sel ? '700' : '400', col: col });
        if (it.bar !== undefined) {
          var bx = m.x + m.w / 2 - 216, bw = 200;
          ctx.fillStyle = 'rgba(255,255,255,0.12)'; ctx.fillRect(bx, y - 12, bw, 10);
          ctx.fillStyle = sel ? P('accent2') : P('accent'); ctx.fillRect(bx, y - 12, bw * it.bar, 10);
        } else if (it.value !== undefined) {
          txt(ctx, it.value, m.x + m.w / 2 - 16, y, { size: 15, spacing: 1, align: 'right', col: sel ? P('accent2') : P('accent') });
        }
      } else {
        txt(ctx, it.label, m.x, y, { size: sel ? 19 : 17, align: 'center', spacing: 2, weight: sel ? '700' : '400', col: col });
      }
      it.x = m.x - m.w / 2; it.y = y - m.h + 6; it.w = m.w; it.h = m.h;
    }
    ctx.restore();
  };

  G.drawPanel = function (ctx, title, sub) {
    ctx.save();
    ctx.fillStyle = P('panel'); ctx.fillRect(0, 0, VW, VH);
    txt(ctx, title, VW / 2, 120, { size: 40, col: P('ink'), align: 'center', spacing: 8, weight: '700', shadow: rgba(P('accent'), 0.8), blur: 20 });
    if (sub) txt(ctx, sub, VW / 2, 152, { size: 14, col: rgba(P('accent'), 0.85), align: 'center', spacing: 2 });
    ctx.strokeStyle = rgba(P('accent'), 0.35); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(VW / 2 - 200, 168); ctx.lineTo(VW / 2 + 200, 168); ctx.stroke();
    ctx.restore();
  };
  G.drawFoot = function (ctx, s) { txt(ctx, s, VW / 2, VH - 22, { size: 12, col: P('textDim'), align: 'center', spacing: 1 }); };

  G.drawTitle = function (ctx, env) {
    var t = this.t, art = Forge.art, cfg = Forge.content.config;
    ctx.save();
    var g = ctx.createLinearGradient(0, 0, 0, VH);
    g.addColorStop(0, 'rgba(2,6,10,0.55)'); g.addColorStop(0.5, 'rgba(2,6,10,0.25)'); g.addColorStop(1, 'rgba(2,6,10,0.8)');
    ctx.fillStyle = g; ctx.fillRect(0, 0, VW, VH);
    if (art.titleHero) { try { art.titleHero(ctx, env); } catch (e) { Forge.err('art.titleHero: ' + e); } }
    else {
      if (!this._hero) this._hero = { x: 0, y: 0, w: 22, h: 22, vx: 0, vy: 0, dashT: 0, dashX: 1, dashY: 0, hurtT: 0, shootT: 0, animT: 0, aim: 0 };
      var h = this._hero; h.animT = t; h.aim = Math.sin(t * 0.8) * 0.6;
      ctx.save(); ctx.translate(VW / 2, 168 + Math.sin(t * 1.5) * 6); ctx.scale(3, 3);
      var rim = Forge.cfg('rim', {}); ctx.shadowColor = rim.color || '#ffffff'; ctx.shadowBlur = 8;
      try { art.player(ctx, h, env); } catch (e) { Forge.err('art.player (title): ' + e); }
      ctx.restore();
    }
    var ly = 272, tc = P('title');
    var lg = ctx.createLinearGradient(0, ly - 46, 0, ly + 10);
    lg.addColorStop(0, tc[0]); lg.addColorStop(0.55, tc[1]); lg.addColorStop(1, tc[2]);
    ctx.shadowColor = P('titleGlow'); ctx.shadowBlur = 26;
    var title = String(Forge.cfg('title', 'FORGE GAME')), size = title.length > 14 ? 52 : 66;
    txt(ctx, title, VW / 2, ly, { size: size, col: lg, align: 'center', spacing: 10, weight: '700' });
    ctx.shadowBlur = 0;
    ctx.strokeStyle = rgba(P('accent'), 0.35); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(VW / 2 - 210, ly + 16); ctx.lineTo(VW / 2 + 210, ly + 16); ctx.stroke();
    var sub = cfg.subtitle || cfg.tagline || '';
    if (sub) txt(ctx, sub, VW / 2, ly + 38, { size: 14, col: P('accent'), align: 'center', spacing: 2 });
    ctx.restore();
    this.drawMenu(ctx);
    var sv = Forge.Save.data;
    if (sv && sv.runs > 0) txt(ctx, 'BEST RUN  ' + sv.bestScore + ' pts   floor ' + sv.bestFloor + '   ' + sv.bestKills + ' kills   ' + sv.wins + ' win' + (sv.wins === 1 ? '' : 's'), VW / 2, VH - 64, { size: 13, col: rgba(P('accent2'), 0.85), align: 'center', spacing: 1 });
    if (cfg.footer) txt(ctx, cfg.footer, VW / 2, VH - 44, { size: 12, col: P('textDim'), align: 'center', spacing: 1 });
    txt(ctx, 'UP / DOWN  choose      ENTER  select      ESC  back', VW / 2, VH - 24, { size: 12, col: 'rgba(160,190,205,0.45)', align: 'center', spacing: 1 });
  };

  G.drawHowto = function (ctx) {
    this.drawPanel(ctx, 'HOW TO PLAY', T('howtoSub', ''));
    var In = Forge.Input, abil = Forge.cfg('abilities', {});
    var rows = [[In.keysLabel('up') + ' ' + In.keysLabel('left') + ' ' + In.keysLabel('down') + ' ' + In.keysLabel('right'), 'move'],
      [In.keysLabel('aimUp') + ' ' + In.keysLabel('aimLeft') + ' ' + In.keysLabel('aimDown') + ' ' + In.keysLabel('aimRight'), 'aim and shoot in that direction'],
      ['MOUSE', 'aim at the pointer; hold the left button to shoot'], [In.keysLabel('attack'), 'shoot at the pointer (or the way you face)']];
    if (abil.dash !== false) rows.push([In.keysLabel('dash'), T('dashHelp', 'dash  -  a quick, safe step in the way you move')]);
    rows.push([In.keysLabel('pause'), 'pause']);
    var extra = Forge.cfg('howto', []);
    for (var k = 0; k < extra.length; k++) rows.push(extra[k]);
    var y = 204, i;
    for (i = 0; i < rows.length; i++) {
      txt(ctx, rows[i][0], VW / 2 - 40, y, { size: 16, col: P('accent2'), align: 'right', spacing: 1, weight: '700' });
      txt(ctx, rows[i][1], VW / 2 - 14, y, { size: 15, col: P('text'), align: 'left', spacing: 1 });
      y += 28;
    }
    var notes = Forge.cfg('howtoNotes', ['Doors stay shut until the room is clear. Clear every floor, pick one upgrade between floors, beat the boss.']);
    y += 6;
    for (i = 0; i < notes.length; i++) { txt(ctx, notes[i], VW / 2, y, { size: 13, col: 'rgba(160,190,205,0.8)', align: 'center' }); y += 21; }
    this.drawMenu(ctx);
  };

  G.drawPaused = function (ctx) {
    ctx.save(); ctx.fillStyle = 'rgba(2,6,10,0.66)'; ctx.fillRect(0, 0, VW, VH);
    txt(ctx, T('paused', 'PAUSED'), VW / 2, 190, { size: 46, col: P('ink'), align: 'center', spacing: 10, weight: '700', shadow: rgba(P('accent'), 0.7), blur: 20 });
    var f = Forge.Actors.floor;
    txt(ctx, f ? f.name + '  -  ' + T('roomWord', 'ROOM') + ' ' + (Forge.Actors.room.id + 1) : '', VW / 2, 222, { size: 14, col: 'rgba(160,190,205,0.8)', align: 'center', spacing: 3 });
    ctx.restore();
    this.drawMenu(ctx);
  };

  // upgrade choice between floors: three cards, then a reroll and a heart to buy with gold
  G.cardRects = function () {
    var rects = [], n = this.offer ? this.offer.length : 3, w = 240, h = 220, gap = 30, x0 = (VW - (n * w + (n - 1) * gap)) / 2, i;
    for (i = 0; i < n; i++) rects.push({ x: x0 + i * (w + gap), y: 150, w: w, h: h });
    rects.push({ x: VW / 2 - 250, y: 408, w: 240, h: 44 }, { x: VW / 2 + 10, y: 408, w: 240, h: 44 });
    return rects;
  };
  G.cardAt = function (m) {
    var r = this.cardRects();
    for (var i = 0; i < r.length; i++) if (m.x > r[i].x && m.x < r[i].x + r[i].w && m.y > r[i].y && m.y < r[i].y + r[i].h) return i;
    return -1;
  };
  G.drawUpgrade = function (ctx, env) {
    var rects = this.cardRects(), n = this.offer.length, p = Forge.Actors.player, i, art = Forge.art;
    ctx.save(); ctx.fillStyle = 'rgba(2,6,10,0.78)'; ctx.fillRect(0, 0, VW, VH);
    txt(ctx, T('upgradeTitle', 'CHOOSE AN UPGRADE'), VW / 2, 96, { size: 34, col: P('ink'), align: 'center', spacing: 7, weight: '700', shadow: rgba(P('accent2'), 0.7), blur: 20 });
    txt(ctx, T('upgradeSub', 'floor cleared  -  pick one'), VW / 2, 124, { size: 14, col: rgba(P('accent'), 0.85), align: 'center', spacing: 3 });
    for (i = 0; i < n; i++) {
      var u = this.offer[i], r = rects[i], sel = i === this.offerIdx, c = u.color || P('accent2');
      ctx.fillStyle = sel ? 'rgba(30,44,66,0.95)' : 'rgba(14,22,34,0.88)'; ctx.fillRect(r.x, r.y - (sel ? 6 : 0), r.w, r.h);
      ctx.strokeStyle = sel ? c : 'rgba(150,175,195,0.35)'; ctx.lineWidth = sel ? 3 : 1.5; ctx.strokeRect(r.x, r.y - (sel ? 6 : 0), r.w, r.h);
      ctx.save(); ctx.translate(0, sel ? -6 : 0);
      try { (art.upgradeIcons && art.upgradeIcons[u.id]) ? art.upgradeIcons[u.id](ctx, u, r.x + r.w / 2, r.y + 64, env) : art.upgradeIcon(ctx, u, r.x + r.w / 2, r.y + 64, env); } catch (e) { Forge.err('art.upgradeIcon: ' + e); }
      txt(ctx, u.name, r.x + r.w / 2, r.y + 134, { size: 17, col: P('ink'), align: 'center', spacing: 2, weight: '700' });
      txt(ctx, u.rarity === 'rare' ? 'RARE' : '', r.x + r.w / 2, r.y + 154, { size: 11, col: c, align: 'center', spacing: 3 });
      var words = String(u.desc || '').split(' '), line = '', y = r.y + 178;
      for (var w = 0; w < words.length; w++) {
        if ((line + ' ' + words[w]).length > 26 && line) { txt(ctx, line, r.x + r.w / 2, y, { size: 13, col: P('text'), align: 'center' }); y += 18; line = words[w]; } else line = line ? line + ' ' + words[w] : words[w];
      }
      txt(ctx, line, r.x + r.w / 2, y, { size: 13, col: P('text'), align: 'center' });
      txt(ctx, String(i + 1), r.x + 14, r.y + 22, { size: 14, col: rgba(c, 0.8), weight: '700' });
      ctx.restore();
    }
    var ex = [{ label: 'REROLL  (' + this.rerollCost() + ' gold)', ok: p.gold >= this.rerollCost() }, { label: 'BUY 2 HEALTH  (' + this.healCost() + ' gold)', ok: p.gold >= this.healCost() && p.hp < p.maxHp }];
    for (i = 0; i < 2; i++) {
      var rr = rects[n + i], sl = this.offerIdx === n + i;
      ctx.fillStyle = sl ? 'rgba(30,44,66,0.95)' : 'rgba(14,22,34,0.8)'; ctx.fillRect(rr.x, rr.y, rr.w, rr.h);
      ctx.strokeStyle = sl ? P('accent2') : 'rgba(150,175,195,0.3)'; ctx.lineWidth = sl ? 2.5 : 1; ctx.strokeRect(rr.x, rr.y, rr.w, rr.h);
      txt(ctx, ex[i].label, rr.x + rr.w / 2, rr.y + 28, { size: 14, col: ex[i].ok ? P('ink') : 'rgba(150,160,170,0.45)', align: 'center', spacing: 1 });
    }
    Forge.art.coinIcon(ctx, VW / 2 - 14, 484, env); txt(ctx, String(p.gold), VW / 2, 490, { size: 16, col: P('ink'), weight: '700' });
    txt(ctx, 'LEFT / RIGHT  choose      1 2 3  pick      ENTER  confirm', VW / 2, VH - 22, { size: 12, col: P('textDim'), align: 'center', spacing: 1 });
    ctx.restore();
  };

  G.runRows = function () {
    var st = this.stats, sv = Forge.Save.data;
    return [['FLOOR', (this.floorIndex + 1) + ' / ' + Forge.content.floors.length], ['ROOMS CLEARED', st.roomsCleared], ['ENEMIES DEFEATED', st.kills], ['GOLD', st.gold],
      ['TIME', fmtTime(st.time)], ['SCORE', st.score], ['BEST SCORE', sv.bestScore]];
  };
  G.drawRunStats = function (ctx, y0) {
    var rows = Forge.cfg('statRows', null), y = y0;
    if (typeof rows === 'function') { try { rows = rows(this.stats, this); } catch (e) { Forge.err('config.statRows: ' + e); rows = null; } }
    if (!rows) rows = this.runRows();
    for (var i = 0; i < rows.length; i++) {
      var v = rows[i][1];
      txt(ctx, rows[i][0], VW / 2 - 30, y, { size: 15, col: 'rgba(170,200,212,0.85)', align: 'right', spacing: 2 });
      txt(ctx, String(v), VW / 2 + 30, y, { size: 17, col: P('accent2'), align: 'left', spacing: 1, weight: '700' });
      y += 27;
    }
    if (this.newBest) txt(ctx, 'NEW BEST SCORE', VW / 2, y + 6, { size: 15, col: P('accent'), align: 'center', spacing: 4, weight: '700' });
  };

  G.drawGameOver = function (ctx) {
    ctx.save(); ctx.fillStyle = 'rgba(14,2,6,0.78)'; ctx.fillRect(0, 0, VW, VH);
    var pulse = 0.5 + 0.5 * Math.sin(this.t * 2);
    txt(ctx, T('gameOver', 'GAME OVER'), VW / 2, 130, { size: 46, col: P('danger'), align: 'center', spacing: 8, weight: '700', shadow: 'rgba(255,60,90,' + (0.5 + pulse * 0.4) + ')', blur: 26 });
    var sub = T('gameOverSub', '');
    if (sub) txt(ctx, sub, VW / 2, 162, { size: 15, col: 'rgba(220,170,185,0.8)', align: 'center', spacing: 2 });
    this.drawRunStats(ctx, 214);
    ctx.restore();
    this.drawMenu(ctx);
  };

  G.drawVictory = function (ctx) {
    var t = this.t, i;
    ctx.save();
    var g = ctx.createLinearGradient(0, 0, 0, VH);
    g.addColorStop(0, 'rgba(6,2,8,0.74)'); g.addColorStop(1, 'rgba(20,4,10,0.88)');
    ctx.fillStyle = g; ctx.fillRect(0, 0, VW, VH);
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    for (i = 0; i < 60; i++) {
      var s = hash1(i * 5.3), x = s * VW, y = VH - (((t * (30 + s * 60) + i * 37) % (VH + 80)));
      ctx.globalAlpha = 0.10 + 0.2 * s; ctx.fillStyle = i % 3 === 0 ? P('accent2') : P('accent');
      ctx.beginPath(); ctx.arc(x, y, 1 + s * 2.6, 0, 6.2832); ctx.fill();
    }
    ctx.restore();
    txt(ctx, T('victory', 'YOU WIN'), VW / 2, 120, { size: 44, col: P('ink'), align: 'center', spacing: 7, weight: '700', shadow: rgba(P('accent2'), 0.85), blur: 28 });
    var vs = T('victorySub', '');
    if (vs) txt(ctx, vs, VW / 2, 154, { size: 15, col: 'rgba(210,230,235,0.85)', align: 'center', spacing: 1 });
    this.drawRunStats(ctx, 200);
    ctx.restore();
    this.drawMenu(ctx);
    var ty = Forge.cfg('thanks', '');
    if (ty) txt(ctx, ty, VW / 2, VH - 24, { size: 12, col: P('textDim'), align: 'center', spacing: 3 });
  };
})();

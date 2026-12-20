/* ============================================================
   FORGE side kit - screens.js
   Menus (title, level select, settings, key remapping, how to
   play, pause, game over, victory), the HUD, and all drawing.
   Every screen can be reached and left with the keyboard (rule 7):
   arrows / W S move, Enter / Space confirm, Esc goes back.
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
    var self = this, sv = Forge.Save.data, n = Forge.content.levels.length, un = Math.min(sv.unlocked || 1, n);
    var items = [];
    items.push({ label: un > 1 ? T('continue', 'CONTINUE') + '  -  ' + T('levelWord', 'LEVEL') + ' ' + un : T('start', 'START GAME'),
      fn: function () { self.beginRun(un > 1 ? un - 1 : 0); } });
    items.push({ label: T('levelSelect', 'LEVEL SELECT'), fn: function () { self.setScreen('levelselect'); } });
    items.push({ label: T('settings', 'SETTINGS'), fn: function () { self.returnTo = 'title'; self.setScreen('settings'); } });
    items.push({ label: T('howto', 'HOW TO PLAY'), fn: function () { self.returnTo = 'title'; self.setScreen('howto'); } });
    this.menu = { items: items, idx: 0, x: VW / 2, y: 330, gap: 46, w: 520, h: 34 };
  };

  G.menuLevels = function () {
    var self = this, items = [], ls = Forge.content.levels, un = Forge.Save.data.unlocked || 1;
    for (var i = 0; i < ls.length; i++) {
      (function (idx) {
        var locked = idx + 1 > un;
        items.push({ label: (locked ? '[ LOCKED ]   ' : '') + (idx + 1) + '.  ' + (ls[idx].name || ('LEVEL ' + (idx + 1))), enabled: !locked,
          fn: function () { Forge.Fade.transition(function () { self.startRun(idx); }); } });
      })(i);
    }
    items.push({ label: 'BACK', fn: function () { self.setScreen('title'); } });
    var L = this.layout(items.length, 220, 470, 40);
    this.menu = { items: items, idx: 0, x: VW / 2, y: L.y, gap: L.gap, w: 640, h: Math.min(32, L.gap - 2 || 32), back: function () { self.setScreen('title'); } };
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
    items.push({ label: 'SCREEN SHAKE', value: d.shake ? 'ON' : 'OFF', adj: function () { d.shake = d.shake ? 0 : 1; Forge.Save.write(); Forge.Audio.sfx('ui'); self.menuSettings(self.menu.idx); } });
    items.push({ label: 'CONTROLS', value: 'REMAP KEYS', fn: function () { self.setScreen('controls'); } });
    items.push({ label: 'RESET PROGRESS', fn: function () { Forge.Save.reset(); Forge.Audio.setVolumes(Forge.Save.data.music, Forge.Save.data.sfx); Forge.Audio.sfx('uiBig'); self.setScreen('settings'); } });
    items.push({ label: 'BACK', fn: function () { self.leaveSettings(); } });
    var L = this.layout(items.length, 230, 440, 44);
    this.menu = { items: items, idx: idx || 0, x: VW / 2, y: L.y, gap: L.gap, w: 560, h: 32, form: true, back: function () { self.leaveSettings(); } };
  };
  G.leaveSettings = function () { this.setScreen(this.returnTo === 'paused' ? 'paused' : 'title'); };

  var ACTION_LABELS = { left: 'MOVE LEFT', right: 'MOVE RIGHT', up: 'UP', down: 'DOWN  (S + JUMP DROPS)', jump: 'JUMP', attack: 'ATTACK', dash: 'DASH', pause: 'PAUSE' };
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
    var L = this.layout(items.length, 200, 470, 34);
    this.menu = { items: items, idx: idx || 0, x: VW / 2, y: L.y, gap: L.gap, w: 640, h: Math.min(30, L.gap), form: true, back: function () { self.setScreen('settings'); } };
  };

  G.menuHowto = function () {
    var self = this;
    this.menu = { items: [{ label: 'BACK', fn: function () { self.leaveSettings(); } }], idx: 0, x: VW / 2, y: 470, gap: 40, w: 300, h: 30, back: function () { self.leaveSettings(); } };
  };

  G.menuPause = function () {
    var self = this;
    var items = [
      { label: 'RESUME', fn: function () { self.resume(); } },
      { label: 'RESTART LEVEL', fn: function () { self.retry(); } },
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
      { label: 'LEVEL SELECT', fn: function () { self.setScreen('levelselect'); } },
      { label: 'QUIT TO TITLE', fn: function () { self.quitToTitle(); } }
    ];
    this.menu = { items: items, idx: 0, x: VW / 2, y: 330, gap: 42, w: 460, h: 32 };
  };

  G.menuVictory = function () {
    var self = this;
    var items = [
      { label: 'PLAY AGAIN', fn: function () { self.beginRun(0); } },
      { label: 'QUIT TO TITLE', fn: function () { self.quitToTitle(); } }
    ];
    this.menu = { items: items, idx: 0, x: VW / 2, y: 430, gap: 42, w: 420, h: 32 };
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
    var ctx = this.ctx, art = Forge.art;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, VW, VH);
    ctx.imageSmoothingEnabled = true;
    var env = this.makeEnv();
    var inWorld = (this.state === 'playing' || this.state === 'paused' || this.state === 'levelclear' || this.state === 'gameover') && this.level;
    if (inWorld) this.renderWorld(ctx, env);
    else if (this.state !== 'story') this.renderMenuBg(ctx, env);

    switch (this.screen) {
      case 'title': this.drawTitle(ctx, env); break;
      case 'levelselect': this.drawLevels(ctx); break;
      case 'settings': this.drawPanel(ctx, 'SETTINGS', 'left / right to adjust'); this.drawMenu(ctx); this.drawFoot(ctx, 'ESC  back'); break;
      case 'controls': this.drawPanel(ctx, 'CONTROLS', 'select a control, press Enter, then press the new key'); this.drawMenu(ctx); this.drawFoot(ctx, 'ESC  back'); break;
      case 'howto': this.drawHowto(ctx); break;
      case 'story': this.drawStory(ctx); break;
      case 'paused': this.drawPaused(ctx); break;
      case 'gameover': this.drawGameOver(ctx); break;
      case 'levelclear': this.drawClear(ctx); break;
      case 'victory': this.drawVictory(ctx); break;
    }
    if (inWorld && this.state !== 'gameover') this.drawHUD(ctx, env);
    if (this.state === 'playing' && this.cardText) this.drawCard(ctx);
    Forge.FX.drawFlash(ctx);
    var sl = num(Forge.cfg('scanlines', 0), 0);
    if (sl > 0) { ctx.save(); ctx.globalAlpha = sl; ctx.fillStyle = '#000'; for (var y = 0; y < VH; y += 3) ctx.fillRect(0, y, VW, 1); ctx.restore(); }
    Forge.Fade.draw(ctx);
  };

  G.renderMenuBg = function (ctx, env) {
    var art = Forge.art;
    try { art.backdrop(ctx, this.menuLevel, env); } catch (e) { Forge.err('art.backdrop: ' + e); ctx.fillStyle = P('bgTop'); ctx.fillRect(0, 0, VW, VH); }
    ctx.drawImage(this.vignette, 0, 0);
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    for (var i = 0; i < 40; i++) {
      var s = hash1(i * 3.7), x = ((s * VW * 2 + this.t * (8 + s * 22)) % (VW + 60)) - 30, y = hash1(i * 9.1) * VH + Math.sin(this.t * 0.6 + i) * 22;
      ctx.globalAlpha = 0.10 + 0.16 * Math.sin(this.t * 1.4 + i);
      ctx.fillStyle = i % 5 === 0 ? P('accent2') : P('accent');
      ctx.beginPath(); ctx.arc(x, y, 1 + s * 2.4, 0, 6.2832); ctx.fill();
    }
    ctx.restore();
  };

  G.renderWorld = function (ctx, env) {
    var L = this.level, art = Forge.art, Cam = Forge.Cam, A = Forge.Actors, i, s;
    try { art.backdrop(ctx, L, env); } catch (e) { Forge.err('art.backdrop: ' + e); ctx.fillStyle = P('bgTop'); ctx.fillRect(0, 0, VW, VH); }
    ctx.save();
    Cam.apply(ctx);
    var vx0 = Cam.x - 80, vx1 = Cam.x + VW + 80;
    for (i = 0; i < L.solids.length; i++) {
      s = L.solids[i];
      if (s.x + s.w < vx0 || s.x > vx1) continue;
      art.solid(ctx, s, env);
    }
    for (i = 0; i < L.hazards.length; i++) {
      var h = L.hazards[i];
      if (h.x + h.w < vx0 || h.x > vx1) continue;
      art.hazard(ctx, h, env);
    }
    A.draw(ctx, env);
    Forge.FX.draw(ctx);
    ctx.restore();
    if (L.dark > 0.02) this.drawDarkness(ctx, L);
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

  // Dark levels (`dark` 0..1): the world is dim, light pools surround the player, pickups, checkpoints, exit, boss.
  G.drawDarkness = function (ctx, L) {
    var d = this.darkCanvas, dx = d.x, Cam = Forge.Cam, A = Forge.Actors, i;
    dx.setTransform(1, 0, 0, 1, 0, 0);
    dx.globalCompositeOperation = 'source-over';
    dx.clearRect(0, 0, VW, VH);
    dx.fillStyle = Forge.cfg('darkColor', 'rgba(1,4,9,') + clamp(L.dark, 0, 0.94) + ')';
    dx.fillRect(0, 0, VW, VH);
    dx.globalCompositeOperation = 'destination-out';
    function hole(wx, wy, r, strength) {
      var sx = wx - Cam.x - Cam.ox, sy = wy - Cam.y - Cam.oy;
      if (sx < -r || sx > VW + r || sy < -r || sy > VH + r) return;
      var g = dx.createRadialGradient(sx, sy, 0, sx, sy, r);
      g.addColorStop(0, 'rgba(0,0,0,' + strength + ')'); g.addColorStop(0.55, 'rgba(0,0,0,' + (strength * 0.55) + ')'); g.addColorStop(1, 'rgba(0,0,0,0)');
      dx.fillStyle = g; dx.beginPath(); dx.arc(sx, sy, r, 0, 6.2832); dx.fill();
    }
    var p = A.player;
    if (p) {
      var flick = 1 + Math.sin(this.t * 13) * 0.03 + Math.sin(this.t * 7.1) * 0.02;
      hole(p.x + p.w / 2, p.y + 14, 210 * flick, 1);
      hole(p.x + p.w / 2, p.y + p.h / 2, 130 * flick, 0.9);
    }
    for (i = 0; i < L.pickups.length; i++) if (!L.pickups[i].taken) hole(L.pickups[i].x, L.pickups[i].y, 62, 0.85);
    for (i = 0; i < L.checkpoints.length; i++) if (L.checkpoints[i].active) hole(L.checkpoints[i].x, L.checkpoints[i].y - 46, 120, 0.9);
    if (L.exit) hole(L.exit.x, L.exit.y - 30, L.exit.open ? 170 : 60, 0.9);
    if (A.boss && !A.boss.dead) hole(A.boss.x + A.boss.w / 2, A.boss.y + A.boss.h - 80, 240, 1);
    for (i = 0; i < L.hazards.length; i++) hole(L.hazards[i].x + L.hazards[i].w / 2, L.hazards[i].y, 54, 0.5);
    dx.globalCompositeOperation = 'source-over';
    ctx.drawImage(d.c, 0, 0);
  };

  // ---------------------------------------------------------------- HUD
  G.drawHUD = function (ctx, env) {
    var p = Forge.Actors.player, L = this.level, art = Forge.art, t = this.t;
    if (!p || !L) return;
    var i;
    for (i = 0; i < p.maxHp; i++) {
      var on = i < p.hp, low = p.hp <= 1 && on;
      art.heart(ctx, 26 + i * 30, 30, on, low, env);
    }
    if (Forge.cfg('abilities', {}).dash !== false) {
      var F = Forge.FEEL, ready = p.dashCd <= 0 && p.canDash;
      ctx.save(); ctx.translate(30, 62);
      ctx.strokeStyle = ready ? rgba(P('accent'), 0.95) : 'rgba(120,150,170,0.35)'; ctx.lineWidth = 3;
      ctx.beginPath();
      var frac = p.dashCd > 0 ? 1 - clamp(p.dashCd / (F.dashCdMs / 1000), 0, 1) : 1;
      ctx.arc(0, 0, 9, -Math.PI / 2, -Math.PI / 2 + frac * 6.2832); ctx.stroke();
      ctx.fillStyle = ready ? P('accent') : 'rgba(120,150,170,0.5)';
      ctx.beginPath(); ctx.moveTo(-3, -4); ctx.lineTo(4, 0); ctx.lineTo(-3, 4); ctx.closePath(); ctx.fill();
      txt(ctx, 'DASH', 18, 4, { size: 10, col: ready ? rgba(P('accent'), 0.9) : 'rgba(150,175,190,0.5)', spacing: 2 });
      ctx.restore();
    }
    ctx.save();
    art.coinIcon(ctx, VW - 118, 32, env);
    txt(ctx, String(this.stats.coins), VW - 96, 38, { size: 20, col: P('ink'), weight: '700' });
    txt(ctx, T('score', 'SCORE') + '  ' + this.stats.score, VW - 26, 66, { size: 13, col: rgba(P('accent'), 0.85), align: 'right', spacing: 1 });
    ctx.restore();

    var b = Forge.Actors.boss;
    if (b && (this.state === 'playing' || this.state === 'levelclear') && b.state !== 'sleep') {
      var bw = 520, bx = (VW - bw) / 2, by = 26, a = clamp(this.bossBarT += this.dt, 0, 1), bc = P('bossBar');
      ctx.save(); ctx.globalAlpha = a;
      txt(ctx, b.name, VW / 2, by - 6, { size: 15, col: P('ink'), align: 'center', spacing: 5, weight: '700' });
      ctx.fillStyle = 'rgba(6,10,16,0.75)'; ctx.fillRect(bx, by, bw, 13);
      ctx.strokeStyle = rgba(bc[0], 0.8); ctx.lineWidth = 1.5; ctx.strokeRect(bx - 1, by - 1, bw + 2, 15);
      var f = clamp(b.hp / b.maxHp, 0, 1), g3 = ctx.createLinearGradient(bx, 0, bx + bw, 0);
      g3.addColorStop(0, bc[0]); g3.addColorStop(0.5, bc[1]); g3.addColorStop(1, bc[2]);
      ctx.fillStyle = g3; ctx.fillRect(bx + 1, by + 1, (bw - 2) * f, 11);
      var ph = b.data.phases || [];
      ctx.fillStyle = 'rgba(0,0,0,0.6)';
      for (i = 1; i < ph.length; i++) ctx.fillRect(bx + bw * clamp(ph[i].below, 0, 1), by, 2, 13);
      if (b.hurtT > 0) { ctx.fillStyle = 'rgba(255,255,255,' + (b.hurtT * 3) + ')'; ctx.fillRect(bx + 1, by + 1, (bw - 2) * f, 11); }
      ctx.restore();
    }
    if (this.levelIndex === 0 && this.hintT < 14 && this.state === 'playing') {      // control hint early in level 1
      var a2 = clamp(14 - this.hintT, 0, 1) * clamp(this.hintT - 1, 0, 1), In = Forge.Input;
      var hint = T('hint', null) || (In.keysLabel('left') + ' / ' + In.keysLabel('right') + ' move     ' + In.keysLabel('jump') + ' jump     ' +
        In.keysLabel('attack') + ' attack' + (Forge.cfg('abilities', {}).dash !== false ? '     ' + In.keysLabel('dash') + ' dash' : ''));
      ctx.save(); ctx.globalAlpha = a2 * 0.85;
      txt(ctx, hint, VW / 2, VH - 26, { size: 14, col: '#cfe6ee', align: 'center', spacing: 1, shadow: 'rgba(0,0,0,0.8)', blur: 4 });
      ctx.restore();
    }
  };

  G.drawCard = function (ctx) {
    var c = this.cardText, t = c.t, d = c.dur, th = this.level.theme || {};
    var a = t < 0.5 ? t / 0.5 : (t > d ? clamp(1 - (t - d) / 0.8, 0, 1) : 1);
    if (a <= 0) return;
    ctx.save(); ctx.globalAlpha = a;
    ctx.fillStyle = 'rgba(3,7,12,0.55)'; ctx.fillRect(0, VH * 0.5 - 78, VW, 156);
    ctx.strokeStyle = rgba(th.crust || P('accent'), 0.5); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(0, VH * 0.5 - 78); ctx.lineTo(VW, VH * 0.5 - 78); ctx.moveTo(0, VH * 0.5 + 78); ctx.lineTo(VW, VH * 0.5 + 78); ctx.stroke();
    txt(ctx, c.name, VW / 2, VH * 0.5 - 22, { size: 40, col: P('ink'), align: 'center', spacing: 8, weight: '700', shadow: rgba(th.glow || P('accent'), 0.9), blur: 22 });
    txt(ctx, c.sub, VW / 2, VH * 0.5 + 8, { size: 15, col: rgba(th.glow2 || P('accent2'), 0.9), align: 'center', spacing: 3 });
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
    if (art.titleHero) art.titleHero(ctx, env);
    else {
      var pc = Forge.cfg('player', {});
      if (!this._hero) this._hero = { x: 0, y: 0, w: num(pc.w, 26), h: num(pc.h, 38), vx: 0, vy: 0, face: 1, onGround: true, sx: 1, sy: 1, runPhase: 0,
        invuln: 0, dead: false, hurtT: 0, attackT: 0, ATK_TIME: 0.26, scarf: [], trail: [], groundY: undefined, animT: 0, blink: false, dashT: 0 };
      var h = this._hero; h.x = -h.w / 2; h.y = -h.h; h.animT = t; h.blink = Math.sin(t * 0.9) > 0.985;
      ctx.save(); ctx.translate(VW / 2, 176 + Math.sin(t * 1.5) * 7); ctx.scale(2.6, 2.6);
      try { art.player(ctx, h, env); } catch (e) { Forge.err('art.player (title): ' + e); }
      ctx.restore();
    }
    var ly = 262, tc = P('title');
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
    if (cfg.footer) txt(ctx, cfg.footer, VW / 2, VH - 44, { size: 12, col: P('textDim'), align: 'center', spacing: 1 });
    txt(ctx, 'UP / DOWN  choose      ENTER  select      ESC  back', VW / 2, VH - 24, { size: 12, col: 'rgba(160,190,205,0.45)', align: 'center', spacing: 1 });
  };

  G.drawLevels = function (ctx) {
    this.drawPanel(ctx, 'LEVELS', T('levelsSub', 'pick where to play'));
    this.drawMenu(ctx);
    var m = this.menu, ls = Forge.content.levels, un = Forge.Save.data.unlocked || 1;
    if (m) for (var i = 0; i < Math.min(ls.length, m.items.length - 1); i++) {
      var th = ls[i].theme || {};
      ctx.save(); ctx.fillStyle = th.crust || P('accent'); ctx.globalAlpha = (i + 1) <= un ? 0.95 : 0.3;
      ctx.beginPath(); ctx.arc(m.x - m.w / 2 - 34, m.y + i * m.gap - 6, 5, 0, 6.2832); ctx.fill(); ctx.restore();
    }
    this.drawFoot(ctx, 'ESC  back');
  };

  G.drawHowto = function (ctx) {
    this.drawPanel(ctx, 'HOW TO PLAY', T('howtoSub', ''));
    var In = Forge.Input, abil = Forge.cfg('abilities', {});
    var rows = [[In.keysLabel('left') + '  /  ' + In.keysLabel('right'), 'move'], [In.keysLabel('jump'), 'jump  (hold for height)'],
      [In.keysLabel('attack'), T('attackHelp', 'attack')]];
    if (abil.dash !== false) rows.push([In.keysLabel('dash'), T('dashHelp', 'dash  -  brief invulnerability, refills on landing')]);
    rows.push([In.keysLabel('down') + '  +  ' + In.keysLabel('jump'), 'drop through a thin platform']);
    rows.push([In.keysLabel('pause'), 'pause']);
    var extra = Forge.cfg('howto', []);
    for (var k = 0; k < extra.length; k++) rows.push(extra[k]);
    var y = 204, i;
    for (i = 0; i < rows.length; i++) {
      txt(ctx, rows[i][0], VW / 2 - 40, y, { size: 16, col: P('accent2'), align: 'right', spacing: 1, weight: '700' });
      txt(ctx, rows[i][1], VW / 2 - 14, y, { size: 15, col: P('text'), align: 'left', spacing: 1 });
      y += 28;
    }
    var notes = Forge.cfg('howtoNotes', []);
    y += 6;
    for (i = 0; i < notes.length; i++) { txt(ctx, notes[i], VW / 2, y, { size: 13, col: 'rgba(160,190,205,0.8)', align: 'center' }); y += 21; }
    this.drawMenu(ctx);
  };

  G.drawStory = function (ctx) {
    var st = Forge.cfg('story', {}), t = this.storyT;
    var g = ctx.createLinearGradient(0, 0, 0, VH);
    g.addColorStop(0, P('bgTop')); g.addColorStop(1, '#000');
    ctx.fillStyle = g; ctx.fillRect(0, 0, VW, VH);
    var lines = st.lines || [], y = 150;
    if (st.title) txt(ctx, st.title, VW / 2, 110, { size: 30, col: P('ink'), align: 'center', spacing: 6, weight: '700', shadow: rgba(P('accent'), 0.6), blur: 18 });
    for (var i = 0; i < lines.length; i++) {
      var a = clamp((t - 0.5 - i * 1.0) / 0.9, 0, 1);
      ctx.save(); ctx.globalAlpha = a;
      txt(ctx, lines[i], VW / 2, y + 12 + i * 32, { size: 18, col: P('text'), align: 'center', spacing: 1 });
      ctx.restore();
    }
    txt(ctx, 'ENTER  continue', VW / 2, VH - 40, { size: 13, col: rgba(P('accent'), 0.5 + 0.4 * Math.sin(this.t * 4)), align: 'center', spacing: 3 });
  };

  G.drawPaused = function (ctx) {
    ctx.save(); ctx.fillStyle = 'rgba(2,6,10,0.66)'; ctx.fillRect(0, 0, VW, VH);
    txt(ctx, T('paused', 'PAUSED'), VW / 2, 190, { size: 46, col: P('ink'), align: 'center', spacing: 10, weight: '700', shadow: rgba(P('accent'), 0.7), blur: 20 });
    txt(ctx, this.level ? this.level.name : '', VW / 2, 222, { size: 14, col: 'rgba(160,190,205,0.8)', align: 'center', spacing: 3 });
    ctx.restore();
    this.drawMenu(ctx);
  };

  G.drawGameOver = function (ctx) {
    ctx.save(); ctx.fillStyle = 'rgba(14,2,6,0.74)'; ctx.fillRect(0, 0, VW, VH);
    var pulse = 0.5 + 0.5 * Math.sin(this.t * 2);
    txt(ctx, T('gameOver', 'GAME OVER'), VW / 2, 180, { size: 46, col: P('danger'), align: 'center', spacing: 8, weight: '700', shadow: 'rgba(255,60,90,' + (0.5 + pulse * 0.4) + ')', blur: 26 });
    var sub = T('gameOverSub', '');
    if (sub) txt(ctx, sub, VW / 2, 214, { size: 15, col: 'rgba(220,170,185,0.8)', align: 'center', spacing: 2 });
    ctx.restore();
    this.drawMenu(ctx);
    txt(ctx, T('levelWord', 'LEVEL') + ' ' + (this.levelIndex + 1) + '  -  ' + (this.level ? this.level.name : ''), VW / 2, VH - 30, { size: 13, col: 'rgba(200,170,180,0.6)', align: 'center', spacing: 2 });
  };

  G.drawClear = function (ctx) {
    var a = clamp(this.clearT / 0.4, 0, 1);
    ctx.save(); ctx.globalAlpha = a;
    ctx.fillStyle = 'rgba(2,8,12,0.5)'; ctx.fillRect(0, 0, VW, VH);
    if (this.bossClear) {
      txt(ctx, T('bossClear', 'BOSS DEFEATED'), VW / 2, VH / 2 - 10, { size: 34, col: P('ink'), align: 'center', spacing: 6, weight: '700', shadow: rgba(P('accent2'), 0.8), blur: 24 });
    } else {
      txt(ctx, T('levelClear', 'LEVEL CLEAR'), VW / 2, VH / 2 - 10, { size: 38, col: P('ink'), align: 'center', spacing: 7, weight: '700', shadow: rgba(P('accent'), 0.8), blur: 22 });
      var cl = T('clearLine', [['COINS', 'coins'], ['KILLS', 'kills'], ['TIME', 'time']]), st = this.stats, parts = [];
      for (var i = 0; i < cl.length; i++) parts.push(cl[i][0] + ' ' + (cl[i][1] === 'time' ? fmtTime(st.time) : st[cl[i][1]]));
      txt(ctx, parts.join('     '), VW / 2, VH / 2 + 30, { size: 15, col: 'rgba(190,220,230,0.9)', align: 'center', spacing: 2 });
    }
    txt(ctx, 'ENTER  skip', VW / 2, VH - 24, { size: 12, col: P('textDim'), align: 'center', spacing: 2 });
    ctx.restore();
  };

  G.drawVictory = function (ctx) {
    var t = this.t, st = this.stats, i;
    ctx.save();
    var g = ctx.createLinearGradient(0, 0, 0, VH);
    g.addColorStop(0, 'rgba(6,2,8,0.72)'); g.addColorStop(1, 'rgba(20,4,10,0.86)');
    ctx.fillStyle = g; ctx.fillRect(0, 0, VW, VH);
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    for (i = 0; i < 60; i++) {
      var s = hash1(i * 5.3), x = s * VW, y = VH - (((t * (30 + s * 60) + i * 37) % (VH + 80)));
      ctx.globalAlpha = 0.10 + 0.2 * s; ctx.fillStyle = i % 3 === 0 ? P('accent2') : P('accent');
      ctx.beginPath(); ctx.arc(x, y, 1 + s * 2.6, 0, 6.2832); ctx.fill();
    }
    ctx.restore();
    txt(ctx, T('victory', 'YOU WIN'), VW / 2, 130, { size: 44, col: P('ink'), align: 'center', spacing: 7, weight: '700', shadow: rgba(P('accent2'), 0.85), blur: 28 });
    var vs = T('victorySub', '');
    if (vs) txt(ctx, vs, VW / 2, 168, { size: 15, col: 'rgba(210,230,235,0.85)', align: 'center', spacing: 1 });
    var rows = Forge.cfg('victoryRows', [['COINS', 'coins'], ['ENEMIES DEFEATED', 'kills'], ['DEFEATS', 'deaths'], ['TIME', 'time'], ['SCORE', 'score']]);
    var y = 226;
    for (i = 0; i < rows.length; i++) {
      txt(ctx, rows[i][0], VW / 2 - 30, y, { size: 16, col: 'rgba(170,200,212,0.85)', align: 'right', spacing: 2 });
      txt(ctx, String(rows[i][1] === 'time' ? fmtTime(st.time) : st[rows[i][1]]), VW / 2 + 30, y, { size: 18, col: P('accent2'), align: 'left', spacing: 1, weight: '700' });
      y += 30;
    }
    ctx.restore();
    this.drawMenu(ctx);
    var ty = Forge.cfg('thanks', '');
    if (ty) txt(ctx, ty, VW / 2, VH - 24, { size: 12, col: P('textDim'), align: 'center', spacing: 3 });
  };
})();

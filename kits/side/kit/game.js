/* ============================================================
   FORGE side kit - game.js
   The screen state machine, level flow, window.__game hooks, boot.
   Screens and drawing are in screens.js (added onto Forge.Game).
   States: title | menu | story | playing | paused | levelclear | gameover | victory
   (menu covers the sub-screens levelselect, settings, controls, howto; see __game.screen)
   ============================================================ */
"use strict";

Forge.Game = {
  canvas: null, ctx: null,
  state: 'boot', screen: 'boot',
  t: 0, dt: 0, levelIndex: 0, level: null,
  god: false, stats: null, menu: null, returnTo: 'title',
  cardText: null, deathT: 0, clearT: 0, bossClear: false, advancing: false, storyT: 0, bossBarT: 0,
  titleDrift: 0, hintT: 0, _env: null, _lastStateKey: '',

  // ---------------------------------------------------------------- boot
  init: function () {
    var self = this, cfg = Forge.content.config || {};
    this.canvas = document.getElementById('game');
    this.ctx = this.canvas.getContext('2d');
    Forge.resetFeel();
    Forge.Save.key = 'forge.' + (cfg.id || 'game') + '.save.v1';
    Forge.Save.load();
    this.stats = this.freshStats();
    Forge.Audio.musicVol = Forge.Save.data.music; Forge.Audio.sfxVol = Forge.Save.data.sfx;
    Forge.Input.init();
    Forge.Input.loadSaved(Forge.Save.data.keys);
    Forge.buildArt();
    if (!Forge.content.levels || !Forge.content.levels.length) throw new Error('content/levels.js defines no levels');

    window.addEventListener('error', function (ev) { Forge.err(String(ev.message) + ' @' + (ev.lineno || '?')); });
    window.addEventListener('unhandledrejection', function (ev) { Forge.err('promise: ' + (ev.reason && ev.reason.message || ev.reason)); });
    this.fitCanvas();
    window.addEventListener('resize', function () { self.fitCanvas(); });
    this.canvas.addEventListener('mousedown', function (ev) { self._mouse(ev); });
    this.canvas.addEventListener('mousemove', function (ev) { self._mouseMove(ev); });

    // a backdrop for the menus: the first level's look on a long wide strip
    var l0 = Forge.content.levels[0];
    this.menuLevel = { theme: l0.theme || {}, seed: num(l0.seed, 7), w: 6000, h: 640, dark: 0, index: 0 };
    if (Forge.art.prepare) { try { Forge.art.prepare(this.menuLevel); } catch (e) { Forge.err('art.prepare: ' + e); } }
    Forge.Cam.setBounds({ x: 0, y: 0, w: 6000, h: 640 });
    this.darkCanvas = offscreen(VW, VH);
    this.buildVignette();

    window.__game = this.hooks();
    this.setScreen('title');
    Forge.Loop.start(function (dt) { self.update(dt); }, function (dt) { self.render(dt); });
    window.__gameReady = true;
  },

  freshStats: function () { return { score: 0, coins: 0, kills: 0, hits: 0, time: 0, checkpoints: 0, deaths: 0, levelsDone: 0 }; },

  fitCanvas: function () {      // rule 4: the canvas stays 960x540; only CSS scales it
    var aw = window.innerWidth - 24, ah = window.innerHeight - 48;
    var s = Math.min(aw / VW, ah / VH);
    if (!(s > 0)) s = 1;
    this.canvas.style.width = Math.floor(VW * s) + 'px';
    this.canvas.style.height = Math.floor(VH * s) + 'px';
  },

  buildVignette: function () {
    var v = offscreen(VW, VH), k = num(Forge.cfg('vignette', 0.5), 0.5);
    var g = v.x.createRadialGradient(VW / 2, VH / 2, VH * 0.32, VW / 2, VH / 2, VH * 0.86);
    g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(1, 'rgba(0,0,0,' + (0.62 * k / 0.5) + ')');
    v.x.fillStyle = g; v.x.fillRect(0, 0, VW, VH);
    this.vignette = v.c;
  },

  makeEnv: function () {
    var e = this._env || (this._env = { pal: Forge.pal, cam: Forge.Cam, cfg: Forge.content.config });
    e.t = this.t; e.level = this.level || this.menuLevel; e.theme = (this.level || this.menuLevel).theme || {};
    return e;
  },

  // ---------------------------------------------------------------- mouse (menus can also be clicked)
  _mousePos: function (ev) {
    var r = this.canvas.getBoundingClientRect();
    return { x: (ev.clientX - r.left) * (VW / r.width), y: (ev.clientY - r.top) * (VH / r.height) };
  },
  _hit: function (m, items) {
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      if (it.enabled === false || it.x === undefined) continue;
      if (m.x > it.x && m.x < it.x + it.w && m.y > it.y && m.y < it.y + it.h) return i;
    }
    return -1;
  },
  _mouse: function (ev) {
    Forge.Audio.unlock();
    if (!this.menu || !this.menu.items || Forge.Fade.busyOut()) return;
    var i = this._hit(this._mousePos(ev), this.menu.items);
    if (i >= 0 && !this.menu.items[i].adj) { this.menu.idx = i; Forge.Audio.sfx('uiBig'); this.menu.items[i].fn(); }
  },
  _mouseMove: function (ev) {
    if (!this.menu || !this.menu.items) return;
    var i = this._hit(this._mousePos(ev), this.menu.items);
    if (i >= 0 && this.menu.idx !== i) { this.menu.idx = i; Forge.Audio.sfx('ui'); }
  },

  // ---------------------------------------------------------------- state
  // setScreen: the one place that changes screens. name -> state string for the contract.
  setScreen: function (name) {
    var map = { title: 'title', levelselect: 'menu', settings: 'menu', controls: 'menu', howto: 'menu', story: 'story', playing: 'playing',
      paused: 'paused', levelclear: 'levelclear', gameover: 'gameover', victory: 'victory' };
    this.screen = name; this.state = map[name] || name; this.menu = null;
    if (name !== 'controls') Forge.Input.capture = null;
    switch (name) {
      case 'title': this.menuTitle(); Forge.Audio.playMusic('title'); break;
      case 'levelselect': this.menuLevels(); Forge.Audio.playMusic('title'); break;
      case 'settings': this.menuSettings(); break;
      case 'controls': this.menuControls(); break;
      case 'howto': this.menuHowto(); break;
      case 'story': this.storyT = 0; break;
      case 'paused': this.menuPause(); break;
      case 'gameover': this.menuGameOver(); break;
      case 'victory': this.menuVictory(); Forge.Audio.playMusic('win'); break;
    }
  },

  // ---------------------------------------------------------------- flow
  // Start a run from level i. With a story card configured, a fresh run from level 0 shows it first.
  beginRun: function (i) {
    var self = this, story = Forge.cfg('story', null);
    Forge.Fade.transition(function () {
      if (i === 0 && story && story.lines && story.lines.length) { self.stats = self.freshStats(); self.pendingLevel = 0; self.setScreen('story'); }
      else self.startRun(i);
    });
  },
  startRun: function (i) { this.stats = this.freshStats(); this.startLevel(i, false); },

  startLevel: function (i, keepStats) {
    var levels = Forge.content.levels;
    i = clamp(Math.floor(num(i)), 0, levels.length - 1);
    var L = Forge.World.build(i, levels[i]);
    if (!keepStats) this.stats = this.stats || this.freshStats();
    this.levelIndex = i; this.level = L;
    if (Forge.art.prepare) { try { Forge.art.prepare(L); } catch (e) { Forge.err('art.prepare: ' + e); } }
    Forge.Actors.reset(L);
    Forge.Cam.setBounds({ x: 0, y: 0, w: L.w, h: L.h });
    var p = Forge.Actors.player;
    Forge.Cam.snapTo(p.x - VW / 2, p.y - VH / 2);
    this.stats.time = 0;
    this.cardText = { name: L.name, sub: L.sub, intro: L.intro, t: 0, dur: L.boss ? 3.4 : 3.0 };
    this.deathT = 0; this.clearT = 0; this.bossClear = false; this.advancing = false; this.bossBarT = 0; this.hintT = 0;
    this.setScreen('playing');
    Forge.Audio.playMusic(L.music);
    var sv = Forge.Save.data;
    if (sv.unlocked < i + 1) { sv.unlocked = Math.min(i + 1, levels.length); Forge.Save.write(); }
  },

  completeLevel: function () {
    if (this.state !== 'playing') return;
    this.stats.levelsDone++;
    Forge.Audio.sfx('levelup');
    this.setScreen('levelclear'); this.clearT = 0; this.advancing = false; this.bossClear = false;
    var sv = Forge.Save.data, n = Forge.content.levels.length, nxt = this.levelIndex + 1;
    if (sv.unlocked < nxt + 1) sv.unlocked = Math.min(nxt + 1, n);
    Forge.Save.write();
  },

  nextLevel: function () {
    var self = this;
    if (this.levelIndex + 1 >= Forge.content.levels.length) { this.doVictory(); return; }
    Forge.Fade.transition(function () { self.startLevel(self.levelIndex + 1, true); });
  },

  doVictory: function () {
    var sv = Forge.Save.data, self = this;
    sv.finished = true; sv.unlocked = Forge.content.levels.length;
    sv.bestScore = Math.max(num(sv.bestScore), this.stats.score);
    Forge.Save.write();
    Forge.Audio.sfx('victory');
    Forge.Fade.transition(function () { self.setScreen('victory'); });
  },

  retry: function () { var self = this; Forge.Fade.transition(function () { self.startLevel(self.levelIndex, true); }); },
  quitToTitle: function () {
    var self = this;
    Forge.Audio.stopMusic();
    Forge.Fade.transition(function () { self.level = null; Forge.Cam.setBounds({ x: 0, y: 0, w: 6000, h: 640 }); self.setScreen('title'); });
  },

  onPlayerDeath: function () { this.stats.deaths++; this.deathT = 0; },

  onBossDefeated: function () {
    var A = Forge.Actors, b = A.boss, FX = Forge.FX;
    Forge.Audio.sfx('victory'); FX.flash(0.8, '#ffffff'); Forge.Cam.shake(10);
    for (var i = 0; i < 40; i++) {
      FX.add({ x: b.x + rnd(0, b.w), y: b.y + rnd(0, b.h), vx: rnd(-260, 260), vy: rnd(-420, -60), life: rnd(0.8, 1.8), size: rnd(2, 6),
        col: pick([Forge.pal('coin'), '#ffffff', Forge.pal('heal')]), g: 260, kind: 'glow' });
    }
    this.level.exit.open = true;
    this.stats.levelsDone++;
    this.setScreen('levelclear'); this.clearT = 0; this.bossClear = true; this.advancing = false;
    Forge.Save.data.finished = true; Forge.Save.write();
  },

  // ---------------------------------------------------------------- update (fixed step)
  update: function (dt) {
    this.dt = dt; this.t += dt;
    var In = Forge.Input, Fade = Forge.Fade, FX = Forge.FX;
    Fade.update(dt);
    Forge.Cam.update(dt);
    if (In.capture) {                        // the controls screen is waiting for a key: never wait forever
      this.captureT = (this.captureT || 0) + dt;
      if (this.captureT > 8) { var cb = In.capture; In.capture = null; this.captureT = 0; cb('Escape'); }
    } else this.captureT = 0;
    var hold = false;
    switch (this.state) {
      case 'title': case 'menu': case 'victory':
        this.titleDrift += dt * 26;
        Forge.Cam.x = (this.titleDrift % 5000);
        Forge.Cam.y = 60 + Math.sin(this.t * 0.25) * 20;
        Forge.Cam.clampTo();
        FX.update(dt);
        this.nav();
        break;
      case 'story':
        this.storyT += dt;
        if (!Fade.busyOut() && (In.menuPressed('confirm') || In.menuPressed('back') || this.storyT > num((Forge.cfg('story', {}) || {}).seconds, 16))) this.endStory();
        break;
      case 'playing': hold = this.updatePlaying(dt); break;
      case 'paused':
        this.nav();
        if (In.justPressed('pause') && this.state === 'paused') this.resume();
        break;
      case 'gameover': FX.update(dt); this.nav(); break;
      case 'levelclear': this.updateClear(dt); break;
    }
    if (!hold) In.endStep();
  },

  endStory: function () {
    var self = this;
    if (this.advancing) return;
    this.advancing = true;
    Forge.Fade.transition(function () { self.advancing = false; self.startRun(self.pendingLevel || 0); });
  },
  resume: function () { this.setScreen('playing'); Forge.Audio.sfx('uiBig'); },

  updateClear: function (dt) {
    var In = Forge.Input, A = Forge.Actors;
    this.clearT += dt;
    Forge.FX.update(dt);
    if (A.player) A.player.animT += dt;
    if (this.level && A.player) Forge.Cam.follow(A.player.x + A.player.w / 2, A.player.y + A.player.h / 2, dt, 0);
    if (this.advancing) return;
    var dur = this.bossClear ? 3.4 : 2.0;
    if (this.clearT > dur || (this.clearT > 0.6 && In.menuPressed('confirm'))) {
      this.advancing = true;
      var self = this;
      if (this.bossClear && this.levelIndex + 1 >= Forge.content.levels.length) this.doVictory();
      else Forge.Fade.transition(function () { self.advancing = false; self.nextLevelNow(); });
    }
  },
  nextLevelNow: function () {
    if (this.levelIndex + 1 >= Forge.content.levels.length) { this.doVictory(); return; }
    this.startLevel(this.levelIndex + 1, true);
  },

  // returns true while hitstop holds the world still (so presses survive the freeze)
  updatePlaying: function (dt) {
    var In = Forge.Input, FX = Forge.FX, A = Forge.Actors, Cam = Forge.Cam;
    if (In.justPressed('pause') || In.pressedSet['Escape']) { this.setScreen('paused'); Forge.Audio.sfx('uiBig'); return false; }
    if (FX.hitstop > 0) { FX.hitstop -= dt; Cam.update(dt); return true; }
    var scale = 1;
    if (FX.slowmo > 0) { FX.slowmo -= dt; scale = FX.slowScale; }
    var wdt = dt * scale;
    this.stats.time += dt; this.hintT += dt;
    if (this.cardText) { this.cardText.t += dt; if (this.cardText.t > this.cardText.dur + 0.8) this.cardText = null; }
    A.update(wdt);
    FX.update(wdt);
    var p = A.player;
    Cam.follow(p.x + p.w / 2, p.y + p.h / 2, dt, clamp(p.vx * 0.28, -110, 110));
    if (p.dead) {                            // kit-owned timer: death always ends in the game-over screen
      this.deathT += dt;
      if (this.deathT > 1.7 && this.state === 'playing') this.setScreen('gameover');
      return false;
    }
    this.deathT = 0;
    var L = this.level;
    if (L.exit && L.exit.open && !L.boss) {
      if (Math.abs((p.x + p.w / 2) - L.exit.x) < 34 && Math.abs((p.y + p.h) - L.exit.y) < 70) this.completeLevel();
    }
    return false;
  },

  // ---------------------------------------------------------------- the hooks: window.__game (see CONTRACT.md)
  hooks: function () {
    var G = this, g = {};
    var def = function (name, fn) { Object.defineProperty(g, name, { get: fn, enumerable: true }); };
    g.version = Forge.version;
    g.ready = true;
    def('title', function () { return Forge.cfg('title', 'FORGE GAME'); });
    def('state', function () { return G.state; });
    def('screen', function () { return G.screen; });
    def('level', function () { return G.levelIndex; });
    def('levelCount', function () { return Forge.content.levels.length; });
    def('levelName', function () { return G.level ? G.level.name : ''; });
    def('levels', function () { return Forge.content.levels.map(function (l) { return l.name || ''; }); });
    def('player', function () {
      var p = Forge.Actors.player;
      if (!G.level || !p) return { x: 0, y: 0, w: 26, h: 38, vx: 0, vy: 0, hp: 0, maxHp: 0, onGround: false, facing: 1, dead: false };
      return { x: p.x, y: p.y, w: p.w, h: p.h, vx: p.vx, vy: p.vy, hp: p.hp, maxHp: p.maxHp, onGround: !!p.onGround, facing: p.face, dead: !!p.dead };
    });
    def('enemies', function () {
      if (!G.level) return [];
      return Forge.Actors.enemies.filter(function (e) { return !e.dead; }).map(function (e) {
        return { id: e.id, kind: e.kind, x: e.x, y: e.y, w: e.w, h: e.h, hp: e.hp, maxHp: e.maxHp, dead: !!e.dead };
      });
    });
    def('boss', function () {
      var b = G.level && Forge.Actors.boss;
      if (!b) return null;
      return { name: b.name, x: b.x, y: b.y, w: b.w, h: b.h, hp: b.hp, maxHp: b.maxHp, phase: b.phase, hittable: !!b.hittable, dead: !!b.dead };
    });
    def('camera', function () { return { x: Forge.Cam.x, y: Forge.Cam.y, w: VW, h: VH }; });
    def('stats', function () { return G.stats; });
    def('errors', function () { return Forge.errors; });
    def('warnings', function () { return Forge.warnings; });
    def('feel', function () { return Forge.FEEL; });
    def('fps', function () { return Forge.Loop.fps; });
    def('frames', function () { return Forge.Loop.frames; });

    // moving only: a tester may use these, a checker never needs more
    g.test = {
      goto: function (n) { Forge.Fade.cancel(); G.startRun(clamp(Math.floor(num(n)), 0, Forge.content.levels.length - 1)); return G.state; },
      toBoss: function () {
        var ls = Forge.content.levels, bi = -1;
        for (var i = 0; i < ls.length; i++) if (ls[i].boss) bi = i;
        if (bi < 0) return null;
        Forge.Fade.cancel(); G.startRun(bi);
        return G.state;
      },
      title: function () { Forge.Fade.cancel(); Forge.Audio.stopMusic(); G.level = null; Forge.Cam.setBounds({ x: 0, y: 0, w: 6000, h: 640 }); G.setScreen('title'); return G.state; },
      pressStart: function () { Forge.Input.inject('Enter'); return G.state; },
      // extras for tests: put the player (centre x, feet y) somewhere; add an enemy (centre x, feet y)
      place: function (x, y) {
        var p = Forge.Actors.player; if (!p) return false;
        p.x = num(x) - p.w / 2; p.y = num(y) - p.h; p.vx = 0; p.vy = 0;
        Forge.Cam.snapTo(p.x - VW / 2, p.y - VH / 2); return true;
      },
      spawn: function (kind, x, y) { var e = Forge.Actors.spawnEnemy(kind, num(x), num(y)); if (e) e.spawnT = 0; return e ? e.id : null; }
    };
    // never used by any checker; for humans only
    g.cheats = {
      god: function (on) { G.god = (on === undefined) ? true : !!on; return G.god; },
      kill: function () {
        var A = Forge.Actors, n = 0, i;
        for (i = A.enemies.length - 1; i >= 0; i--) if (!A.enemies[i].dead) { A.enemies[i].spawnT = 0; A.killEnemy(A.enemies[i], 1); n++; }
        if (A.boss && !A.boss.dead) { A.boss.hittable = true; Forge.Boss.hit(A.boss, A.boss.hp, A.boss.x, 1, { x: A.boss.x, y: A.boss.y, w: A.boss.w, h: A.boss.h }); }
        return n;
      },
      win: function () { G.doVictory(); return G.state; },
      setHp: function (n) { var p = Forge.Actors.player; if (p) p.hp = clamp(Math.floor(num(n)), 0, p.maxHp); return p ? p.hp : -1; }
    };
    return g;
  }
};

// ---------------------------------------------------------------- boot (after all scripts, including content, have loaded)
Forge.start = function () {
  if (Forge._started) return;
  Forge._started = true;
  try {
    Forge.Game.init();
  } catch (e) {
    window.__bootError = String(e && e.stack || e);
    Forge.err('boot: ' + e);
    var c = document.getElementById('game');
    if (c && c.getContext) {
      var x = c.getContext('2d');
      x.fillStyle = '#12040a'; x.fillRect(0, 0, VW, VH);
      x.fillStyle = '#ff8a9c'; x.font = '16px monospace';
      x.fillText('Game failed to start: ' + e, 20, 40);
    }
  }
};
window.addEventListener('load', function () { Forge.start(); });

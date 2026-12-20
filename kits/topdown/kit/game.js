/* ============================================================
   FORGE top-down kit - game.js
   The screen state machine, run and floor flow, window.__game hooks,
   boot. Screens and drawing are in screens.js (added onto Forge.Game).
   States: title | menu | playing | paused | upgrade | gameover | victory
   (menu covers the sub-screens settings, controls, howto; see __game.screen)
   ============================================================ */
"use strict";

Forge.Game = {
  canvas: null, ctx: null,
  state: 'boot', screen: 'boot',
  t: 0, dt: 0, floorIndex: 0, runSeed: 1,
  god: false, stats: null, menu: null, returnTo: 'title',
  cardText: null, deathT: 0, winT: -1, changing: false, advancing: false, bossBarT: 0, hintT: 0, newBest: false,
  titleDrift: 0, _env: null, offer: null, offerIdx: 0, rerolls: 0,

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
    Forge.Input.bindMouse(this.canvas);
    Forge.Input.loadSaved(Forge.Save.data.keys);
    Forge.buildArt();
    if (!Forge.content.floors || !Forge.content.floors.length) throw new Error('content/rooms.js defines no floors');
    if (!Forge.content.enemies || !Object.keys(Forge.content.enemies).length) throw new Error('content/enemies.js defines no enemies');
    this.checkContent();

    window.addEventListener('error', function (ev) { Forge.err(String(ev.message) + ' @' + (ev.lineno || '?')); });
    window.addEventListener('unhandledrejection', function (ev) { Forge.err('promise: ' + (ev.reason && ev.reason.message || ev.reason)); });
    this.fitCanvas();
    window.addEventListener('resize', function () { self.fitCanvas(); });
    this.canvas.addEventListener('mousedown', function (ev) { self._mouse(ev); });
    this.canvas.addEventListener('mousemove', function (ev) { self._mouseMove(ev); });

    // a backdrop for the menus: the first floor's look
    var f0 = Forge.content.floors[0];
    this.menuRoom = { theme: f0.theme || {}, tiles: null, doors: {}, doorTiles: {}, spikes: [], floor: { theme: f0.theme || {}, def: f0 } };
    this.darkCanvas = offscreen(VW, VH);
    this.buildVignette();

    window.__game = this.hooks();
    this.setScreen('title');
    Forge.Loop.start(function (dt) { self.update(dt); }, function (dt) { self.render(dt); });
    window.__gameReady = true;
  },

  // authoring mistakes show up in __game.warnings instead of failing later
  checkContent: function () {
    var W = Forge.warnings, en = Forge.content.enemies, k;
    for (k in en) Forge.enemyDef(k);
    Forge.content.floors.forEach(function (f, i) {
      if (!f.enemies || !f.enemies.length) { if (!f.boss) W.push('floor ' + (i + 1) + ' has no enemies list'); }
      (f.enemies || []).forEach(function (it) { var kk = typeof it === 'string' ? it : it.kind; if (!en[kk]) W.push('floor ' + (i + 1) + ' uses unknown enemy "' + kk + '"'); });
    });
    var hasBoss = Forge.content.floors.some(function (f) { return f.boss; });
    if (!hasBoss) W.push('no floor has boss: true (the run would never end)');
    if (hasBoss && !Forge.content.boss) W.push('a floor has boss: true but content/boss.js defines no boss (using the default)');
    var last = Forge.content.floors[Forge.content.floors.length - 1];
    if (hasBoss && !last.boss) W.push('the boss floor is not the last floor');
  },

  freshStats: function () { return { score: 0, gold: 0, kills: 0, time: 0, deaths: 0, roomsCleared: 0, floorsDone: 0 }; },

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
    var e = this._env || (this._env = { pal: Forge.pal, cfg: Forge.content.config });
    var R = Forge.Actors.room;
    e.t = this.t; e.room = R || this.menuRoom; e.theme = (R && R.floor && R.floor.theme) || (this.menuRoom && this.menuRoom.theme) || {};
    return e;
  },

  // ---------------------------------------------------------------- mouse (menus can also be clicked)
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
    if (this.state === 'upgrade') { this.clickUpgrade(); return; }
    if (!this.menu || !this.menu.items || Forge.Fade.busyOut()) return;
    var i = this._hit(Forge.Input.mouse, this.menu.items);
    if (i >= 0 && !this.menu.items[i].adj) { this.menu.idx = i; Forge.Audio.sfx('uiBig'); this.menu.items[i].fn(); }
  },
  _mouseMove: function (ev) {
    if (this.state === 'upgrade') { var u = this.cardAt(Forge.Input.mouse); if (u >= 0 && u !== this.offerIdx) { this.offerIdx = u; Forge.Audio.sfx('ui'); } return; }
    if (!this.menu || !this.menu.items) return;
    var i = this._hit(Forge.Input.mouse, this.menu.items);
    if (i >= 0 && this.menu.idx !== i) { this.menu.idx = i; Forge.Audio.sfx('ui'); }
  },

  // ---------------------------------------------------------------- state
  setScreen: function (name) {
    var map = { title: 'title', settings: 'menu', controls: 'menu', howto: 'menu', playing: 'playing', paused: 'paused', upgrade: 'upgrade', gameover: 'gameover', victory: 'victory' };
    this.screen = name; this.state = map[name] || name; this.menu = null;
    if (name !== 'controls') Forge.Input.capture = null;
    switch (name) {
      case 'title': this.menuTitle(); Forge.Audio.playMusic('title'); break;
      case 'settings': this.menuSettings(); break;
      case 'controls': this.menuControls(); break;
      case 'howto': this.menuHowto(); break;
      case 'paused': this.menuPause(); break;
      case 'gameover': this.menuGameOver(); break;
      case 'victory': this.menuVictory(); Forge.Audio.playMusic('win'); break;
    }
  },

  // ---------------------------------------------------------------- flow
  beginRun: function (fi) {
    var self = this;
    Forge.Fade.transition(function () { self.startRun(fi || 0); });
  },
  startRun: function (fi) {
    var floors = Forge.content.floors;
    fi = clamp(Math.floor(num(fi)), 0, floors.length - 1);
    this.stats = this.freshStats();
    this.runSeed = num(Forge.cfg('seed', 0), 0) || (1 + Math.floor(Math.random() * 1e9));
    this.god = false; this.deathT = 0; this.winT = -1; this.changing = false; this.advancing = false; this.newBest = false; this.hintT = 0;
    this.floorIndex = fi;
    Forge.Actors.newRun(fi);
    this.floorCard();
    this.setScreen('playing');
    Forge.Audio.playMusic(floors[fi].music || 'play');
  },
  floorCard: function () {
    var f = Forge.content.floors[this.floorIndex];
    this.cardText = { name: f.name || ('FLOOR ' + (this.floorIndex + 1)), sub: (Forge.cfg('text', {}).floorWord || 'FLOOR') + ' ' + (this.floorIndex + 1) + ' / ' + Forge.content.floors.length,
      intro: f.intro || '', t: 0, dur: 2.4 };
  },
  floorHasNext: function () { return this.floorIndex + 1 < Forge.content.floors.length; },

  // through a door: fade out, swap rooms, fade in (a kit-owned timer, rule 3)
  changeRoom: function (d) {
    var self = this, A = Forge.Actors, R = A.room, to = R.doors[d] && R.doors[d].to;
    if (this.changing || to === undefined) return;
    this.changing = true; this.changeT = 0;
    Forge.Fade.transition(function () {
      var nr = A.floor.rooms[to];
      self.changing = false;
      if (nr) A.enterRoom(nr, Forge.World.DIRS[d].opp);
    }, 0.12, 0.16);
  },

  // the portal: this floor is done. More floors: pick an upgrade. (The boss floor has no portal when it is the last.)
  floorComplete: function () {
    if (this.state !== 'playing' || this.advancing) return;
    this.stats.floorsDone++;
    Forge.Audio.sfx('levelup');
    this.advancing = true;
    this.makeOffer();
    var self = this;
    Forge.Fade.transition(function () { self.advancing = false; self.setScreen('upgrade'); }, 0.25, 0.2);
  },

  makeOffer: function () {
    var pool = Forge.upgradePool().filter(function (u) {
      var max = num(u.max, 3), have = 0, ups = Forge.Actors.player.ups;
      for (var i = 0; i < ups.length; i++) if (ups[i] === (u.id || u.name)) have++;
      return have < max;
    });
    var out = [], list = pool.slice(), want = 3;
    while (out.length < want && list.length) {
      var sum = 0, i; for (i = 0; i < list.length; i++) sum += list[i].rarity === 'rare' ? 1 : 3;
      var r = Math.random() * sum, k = 0;
      for (i = 0; i < list.length; i++) { r -= list[i].rarity === 'rare' ? 1 : 3; if (r <= 0) { k = i; break; } }
      out.push(list.splice(k, 1)[0]);
    }
    if (!out.length) out.push({ id: 'rest', name: 'REST', desc: 'heal 2', effect: { heal: 2 }, color: '#ff7aa8' });
    this.offer = out; this.offerIdx = 0;
  },
  pickUpgrade: function (i) {
    var self = this, A = Forge.Actors, p = A.player, n = this.offer.length;
    if (this.advancing) return;
    if (i < n) {
      A.applyUpgrade(this.offer[i]);
      this.advancing = true;
      Forge.Fade.transition(function () { self.advancing = false; self.nextFloor(); }, 0.25, 0.3);
    } else if (i === n) {            // reroll
      var cost = this.rerollCost();
      if (p.gold >= cost) { p.gold -= cost; this.rerolls++; this.makeOffer(); Forge.Audio.sfx('pick'); this.offerIdx = 0; } else Forge.Audio.sfx('lock');
    } else {                         // buy a heart
      var hc = this.healCost();
      if (p.gold >= hc && p.hp < p.maxHp) { p.gold -= hc; p.hp = Math.min(p.maxHp, p.hp + 2); Forge.Audio.sfx('heal'); } else Forge.Audio.sfx('lock');
    }
  },
  rerollCost: function () { return 5 + this.rerolls * 3; },
  healCost: function () { return 8; },
  nextFloor: function () {
    this.floorIndex++;
    if (this.floorIndex >= Forge.content.floors.length) { this.doVictory(); return; }
    this.rerolls = 0;
    Forge.Actors.startFloor(this.floorIndex);
    this.floorCard();
    this.setScreen('playing');
    Forge.Audio.playMusic(Forge.content.floors[this.floorIndex].music || 'play');
  },

  recordRun: function (won) {
    var sv = Forge.Save.data, st = this.stats;
    sv.runs = num(sv.runs) + 1; if (won) sv.wins = num(sv.wins) + 1;
    if (st.score > num(sv.bestScore)) { sv.bestScore = st.score; this.newBest = true; }
    sv.bestFloor = Math.max(num(sv.bestFloor), this.floorIndex + 1 - (won ? 0 : 0));
    sv.bestRooms = Math.max(num(sv.bestRooms), st.roomsCleared);
    sv.bestKills = Math.max(num(sv.bestKills), st.kills);
    if (won && (!num(sv.bestTime) || st.time < sv.bestTime)) sv.bestTime = st.time;
    Forge.Save.write();
  },
  doVictory: function () {
    var self = this;
    if (this.state === 'victory') return;
    this.recordRun(true);
    Forge.Audio.sfx('victory');
    Forge.Fade.transition(function () { self.setScreen('victory'); });
  },
  doGameOver: function () {
    if (this.state !== 'playing') return;
    this.recordRun(false);
    this.setScreen('gameover');
  },
  retry: function () { this.beginRun(0); },
  quitToTitle: function () {
    var self = this;
    Forge.Audio.stopMusic();
    Forge.Fade.transition(function () { Forge.Actors.room = null; Forge.Actors.boss = null; self.setScreen('title'); });
  },

  onPlayerDeath: function () { this.stats.deaths++; this.deathT = 0; },
  onBossDefeated: function () {
    this.bossBarT = 0;
    if (!this.floorHasNext()) this.winT = 0;
  },

  // ---------------------------------------------------------------- update (fixed step)
  update: function (dt) {
    this.dt = dt; this.t += dt;
    var In = Forge.Input, Fade = Forge.Fade, FX = Forge.FX;
    Fade.update(dt);
    Forge.Cam.update(dt);
    In.tickMouse(dt);
    if (this.changing) { this.changeT += dt; if (this.changeT > 1.5 && !Fade.dur) this.changing = false; }     // a transition can never wedge the game
    if (In.capture) {                        // the controls screen is waiting for a key: never wait forever
      this.captureT = (this.captureT || 0) + dt;
      if (this.captureT > 8) { var cb = In.capture; In.capture = null; this.captureT = 0; cb('Escape'); }
    } else this.captureT = 0;
    var hold = false;
    switch (this.state) {
      case 'title': case 'menu': case 'victory':
        this.titleDrift += dt;
        FX.update(dt);
        this.nav();
        break;
      case 'playing': hold = this.updatePlaying(dt); break;
      case 'paused':
        this.nav();
        if (In.justPressed('pause') && this.state === 'paused') this.resume();
        break;
      case 'upgrade': FX.update(dt); this.updateUpgrade(dt); break;
      case 'gameover': FX.update(dt); this.nav(); break;
    }
    if (!hold) In.endStep();
  },
  resume: function () { this.setScreen('playing'); Forge.Audio.sfx('uiBig'); },

  updateUpgrade: function (dt) {
    var In = Forge.Input, n = this.offer.length, total = n + 2;
    if (Forge.Fade.busyOut() || this.advancing) return;
    if (In.menuPressed('right')) { this.offerIdx = (this.offerIdx + 1) % total; Forge.Audio.sfx('ui'); }
    else if (In.menuPressed('left')) { this.offerIdx = (this.offerIdx + total - 1) % total; Forge.Audio.sfx('ui'); }
    else if (In.menuPressed('down') && this.offerIdx < n) { this.offerIdx = n; Forge.Audio.sfx('ui'); }
    else if (In.menuPressed('up') && this.offerIdx >= n) { this.offerIdx = 0; Forge.Audio.sfx('ui'); }
    for (var i = 0; i < 3; i++) if (In.pressedSet['Digit' + (i + 1)] && i < n) this.offerIdx = i;
    if (In.menuPressed('confirm')) this.pickUpgrade(this.offerIdx);
  },
  clickUpgrade: function () { var u = this.cardAt(Forge.Input.mouse); if (u >= 0 && !Forge.Fade.busyOut()) { this.offerIdx = u; this.pickUpgrade(u); } },

  // returns true while hitstop holds the world still (so presses survive the freeze)
  updatePlaying: function (dt) {
    var In = Forge.Input, FX = Forge.FX, A = Forge.Actors;
    if (In.justPressed('pause') || In.pressedSet['Escape']) { this.setScreen('paused'); Forge.Audio.sfx('uiBig'); return false; }
    if (FX.hitstop > 0) { FX.hitstop -= dt; return true; }
    this.stats.time += dt; this.hintT += dt;
    if (this.cardText) { this.cardText.t += dt; if (this.cardText.t > this.cardText.dur + 0.8) this.cardText = null; }
    A.update(dt);
    FX.update(dt);
    var p = A.player;
    if (p.dead) {                            // kit-owned timer: death always ends in the game-over screen
      this.deathT += dt;
      if (this.deathT > 1.6) this.doGameOver();
      return false;
    }
    if (this.winT >= 0) { this.winT += dt; if (this.winT > 3.2) { this.winT = -1; this.doVictory(); } }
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
    def('floor', function () { return G.floorIndex; });
    def('floorCount', function () { return Forge.content.floors.length; });
    def('floorName', function () { return Forge.Actors.floor && G.state !== 'title' ? Forge.Actors.floor.name : ''; });
    def('level', function () { return G.floorIndex; });                      // the contract's name for the same thing
    def('levelCount', function () { return Forge.content.floors.length; });
    def('levelName', function () { return Forge.Actors.floor && G.state !== 'title' ? Forge.Actors.floor.name : ''; });
    def('levels', function () { return Forge.content.floors.map(function (f) { return f.name || ''; }); });
    def('roomIndex', function () { var R = Forge.Actors.room; return R ? R.id : 0; });
    def('room', function () {
      var R = Forge.Actors.room;
      if (!R || !G.hasRun()) return { id: 0, gx: 0, gy: 0, kind: 'none', cleared: false, locked: false, wave: 0, waves: 0, enemiesLeft: 0, doors: {}, bounds: { x: 0, y: 0, w: VW, h: VH }, rooms: 0 };
      var left = 0, i, A = Forge.Actors, doors = {}, d;
      for (i = 0; i < A.enemies.length; i++) if (!A.enemies[i].dead) left++;
      for (d in R.doors) doors[d] = !!R.doors[d].open;
      return { id: R.id, gx: R.gx, gy: R.gy, kind: R.kind, template: R.tpl, cleared: !!R.cleared, locked: !!R.locked, wave: Math.max(0, R.wave), waves: R.waves.length,
        enemiesLeft: left, doors: doors, exit: !!R.portal, bounds: { x: 0, y: 0, w: VW, h: VH }, rooms: A.floor.rooms.length };
    });
    def('player', function () {
      var p = Forge.Actors.player;
      if (!p || !G.hasRun()) return { x: 480, y: 270, w: 22, h: 22, vx: 0, vy: 0, hp: 0, maxHp: 0, facing: 0, aim: 0, dashing: false, invuln: false, dead: false };
      return { x: p.x, y: p.y, w: p.w, h: p.h, vx: p.vx, vy: p.vy, hp: p.hp, maxHp: p.maxHp, facing: p.face, aim: p.aim, dashing: p.dashT > 0, invuln: p.invuln > 0,
        dead: !!p.dead, gold: p.gold, upgrades: p.ups.slice() };
    });
    def('enemies', function () {
      if (!G.hasRun()) return [];
      return Forge.Actors.enemies.filter(function (e) { return !e.dead; }).map(function (e) {
        return { id: e.id, kind: e.kind, x: e.x, y: e.y, w: e.w, h: e.h, hp: e.hp, maxHp: e.maxHp, dead: !!e.dead, spawning: e.state === 'spawn' };
      });
    });
    def('boss', function () {
      var b = G.hasRun() && Forge.Actors.boss;
      if (!b) return null;
      return { name: b.name, x: b.x, y: b.y, w: b.w, h: b.h, hp: b.hp, maxHp: b.maxHp, phase: b.phase, hittable: !!b.hittable, dead: !!b.dead };
    });
    def('camera', function () { return { x: 0, y: 0, w: VW, h: VH }; });
    def('stats', function () { return G.stats; });
    def('errors', function () { return Forge.errors; });
    def('warnings', function () { return Forge.warnings; });
    def('feel', function () { return Forge.FEEL; });
    def('fps', function () { return Forge.Loop.fps; });
    def('frames', function () { return Forge.Loop.frames; });
    def('offer', function () { return G.state === 'upgrade' && G.offer ? G.offer.map(function (u) { return u.name; }) : []; });

    // moving only: a tester may use these, a checker never needs more
    g.test = {
      goto: function (n) { Forge.Fade.cancel(); G.startRun(clamp(Math.floor(num(n)), 0, Forge.content.floors.length - 1)); return G.state; },
      toBoss: function () {
        var fs = Forge.content.floors, bi = -1;
        for (var i = 0; i < fs.length; i++) if (fs[i].boss) bi = i;
        if (bi < 0) return null;
        Forge.Fade.cancel(); G.startRun(bi);
        var A = Forge.Actors, F = A.floor, d = Object.keys(F.last.doors)[0];
        A.enterRoom(F.last, d);
        return G.state;
      },
      title: function () { Forge.Fade.cancel(); Forge.Audio.stopMusic(); Forge.Actors.room = null; Forge.Actors.boss = null; G.setScreen('title'); return G.state; },
      pressStart: function () { Forge.Input.inject('Enter'); return G.state; },
      // extras for tests: put the player (centre x, y) somewhere; add an enemy (centre x, y)
      place: function (x, y) {
        var p = Forge.Actors.player; if (!p || !Forge.Actors.room) return false;
        p.x = num(x, 480); p.y = num(y, 270); p.vx = p.vy = 0; return true;
      },
      spawn: function (kind, x, y) { var e = Forge.Actors.spawnEnemy(kind, num(x, 480), num(y, 270), { spawnT: 0 }); if (e) { e.state = 'idle'; e.stateT = 0; } return e ? e.id : null; }
    };
    // never used by any checker; for humans only
    g.cheats = {
      god: function (on) { G.god = (on === undefined) ? true : !!on; return G.god; },
      kill: function () {
        var A = Forge.Actors, n = 0, i;
        for (i = A.enemies.length - 1; i >= 0; i--) if (!A.enemies[i].dead) { A.killEnemy(A.enemies[i], 0); n++; }
        if (A.boss && !A.boss.dead) { A.boss.hittable = true; Forge.Boss.hit(A.boss, A.boss.hp, { x: A.boss.x, y: A.boss.y }); }
        return n;
      },
      win: function () { G.doVictory(); return G.state; },
      setHp: function (n) { var p = Forge.Actors.player; if (p) p.hp = clamp(Math.floor(num(n)), 0, p.maxHp); return p ? p.hp : -1; }
    };
    return g;
  },
  hasRun: function () { return !!(Forge.Actors.player && Forge.Actors.room); }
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

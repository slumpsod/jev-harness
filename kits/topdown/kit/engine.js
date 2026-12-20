/* ============================================================
   FORGE top-down kit - engine.js
   FEEL numbers, input (keys + mouse, with rebinding), screen shake, FX
   (particles, hitstop, flash, text), procedural audio, save, fades,
   and the fixed-timestep loop.
   ============================================================ */
"use strict";

var VW = Forge.VW, VH = Forge.VH, TILE = Forge.TILE;

// ---------------------------------------------------------------- FEEL
// Every feel number lives here. window.__game.feel is this very object: write to it and it applies at once.
Forge.FEEL_DEFAULTS = {
  moveSpeed: 215,       // top walking speed, px/s
  accel: 2600,          // acceleration, px/s^2
  decel: 3000,          // friction when no move key is held
  dashSpeed: 600,       // dash speed, px/s
  dashMs: 150,          // dash length
  dashCdMs: 650,        // wait between dashes
  dashInvulnMs: 220,    // invulnerable this long from the start of a dash
  attackMs: 240,        // time between shots (the player's rate stat divides it)
  attackReach: 380,     // how far a bolt flies, px (the player's range stat multiplies it)
  boltSpeed: 620,       // bolt speed, px/s
  aimAssist: 0.5,       // keyboard aiming snaps to an enemy within this many radians of the aimed direction (0 = off)
  hitstopMs: 55,        // freeze on a hit (also scales kill/boss freezes)
  shake: 1,             // screen shake multiplier (0 = none)
  knockback: 1,         // knockback multiplier, applies to enemies and the player
  invulnMs: 1000,       // invulnerable this long after being hurt
  enemySpeedMul: 1,     // multiplies every enemy's speeds
  enemyHpMul: 1,        // multiplies every enemy's hp (rounded up, at least 1)
  bossHpMul: 1,         // multiplies the boss's hp
  enemyShotMul: 1       // multiplies the speed of every enemy projectile
};
Forge.FEEL = {};
Forge.resetFeel = function () {
  var k, d = Forge.FEEL_DEFAULTS, o = (Forge.content.config && Forge.content.config.feel) || {};
  for (k in d) Forge.FEEL[k] = d[k];
  for (k in o) if (typeof o[k] === 'number' && isFinite(o[k])) Forge.FEEL[k] = o[k];
};
Forge.resetFeel();

// ---------------------------------------------------------------- input
// Keys: WASD move, arrows aim and shoot, mouse aims (left button shoots), Shift / Space dash. Everything can be rebound
// in the settings screen. Menus always use fixed keys (MENU) so a bad rebinding can never lock a player out (rule 7).
Forge.Input = {
  down: {}, pressedSet: {}, releasedSet: {},
  ACTIONS: ['left', 'right', 'up', 'down', 'aimLeft', 'aimRight', 'aimUp', 'aimDown', 'attack', 'dash', 'pause'],
  DEFAULTS: {
    left: ['KeyA'], right: ['KeyD'], up: ['KeyW'], down: ['KeyS'],
    aimLeft: ['ArrowLeft'], aimRight: ['ArrowRight'], aimUp: ['ArrowUp'], aimDown: ['ArrowDown'],
    attack: ['KeyJ', 'KeyX'], dash: ['ShiftLeft', 'ShiftRight', 'Space'], pause: ['Escape', 'KeyP']
  },
  MENU: {
    up: ['ArrowUp', 'KeyW'], down: ['ArrowDown', 'KeyS'], left: ['ArrowLeft', 'KeyA'], right: ['ArrowRight', 'KeyD'],
    confirm: ['Enter', 'NumpadEnter', 'Space', 'KeyJ'], back: ['Escape', 'Backspace']
  },
  bindings: {},
  capture: null,          // function(code) while the controls screen waits for a key
  // the mouse: position in 960x540 canvas units, whether the button is down, a short click buffer, and whether it is the
  // aim in use (it stops being the aim as soon as an aim key is pressed, and starts again when the mouse moves)
  mouse: { x: 480, y: 270, down: false, click: 0, used: false },

  init: function () {
    var self = this;
    this.resetBindings();
    window.addEventListener('keydown', function (e) {
      var block = ['Space', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Tab', 'Backspace'];
      if (block.indexOf(e.code) >= 0) e.preventDefault();
      if (self.capture) {
        if (!e.repeat) { var cb = self.capture; self.capture = null; cb(e.code); }
        return;
      }
      if (!e.repeat) self.pressedSet[e.code] = true;
      self.down[e.code] = true;
      if (/^Arrow/.test(e.code)) self.mouse.used = false;
      Forge.Audio.unlock();
    }, { passive: false });
    window.addEventListener('keyup', function (e) {
      self.down[e.code] = false;
      self.releasedSet[e.code] = true;
    });
    window.addEventListener('blur', function () { self.down = {}; self.mouse.down = false; });
  },
  // the canvas gives the mouse its coordinates (see Game.init)
  bindMouse: function (canvas) {
    var self = this, m = this.mouse;
    function pos(ev) {
      var r = canvas.getBoundingClientRect();
      if (!(r.width > 0)) return;
      m.x = (ev.clientX - r.left) * (Forge.VW / r.width); m.y = (ev.clientY - r.top) * (Forge.VH / r.height);
    }
    canvas.addEventListener('mousemove', function (ev) { pos(ev); m.used = true; });
    canvas.addEventListener('mousedown', function (ev) { pos(ev); m.used = true; if (ev.button === 0) { m.down = true; m.click = 0.16; } Forge.Audio.unlock(); });
    window.addEventListener('mouseup', function (ev) { if (ev.button === 0) m.down = false; });
    canvas.addEventListener('contextmenu', function (ev) { ev.preventDefault(); });
  },
  tickMouse: function (dt) { if (this.mouse.click > 0) this.mouse.click = Math.max(0, this.mouse.click - dt); },

  // defaults come from the kit, overridden by content/config.js `controls`, then by the player's save
  resetBindings: function () {
    var cc = (Forge.content.config && Forge.content.config.controls) || {};
    this.bindings = {};
    for (var i = 0; i < this.ACTIONS.length; i++) {
      var a = this.ACTIONS[i];
      this.bindings[a] = (cc[a] && cc[a].length ? cc[a] : this.DEFAULTS[a]).slice();
    }
  },
  loadSaved: function (keys) {
    if (!keys) return;
    for (var a in keys) if (this.bindings[a] && keys[a] && keys[a].length) this.bindings[a] = keys[a].slice(0, 4);
  },
  isDown: function (action) {
    var codes = this.bindings[action]; if (!codes) return false;
    for (var i = 0; i < codes.length; i++) if (this.down[codes[i]]) return true;
    return false;
  },
  justPressed: function (action) {
    var codes = this.bindings[action]; if (!codes) return false;
    for (var i = 0; i < codes.length; i++) if (this.pressedSet[codes[i]]) return true;
    return false;
  },
  justReleased: function (action) {
    var codes = this.bindings[action]; if (!codes) return false;
    for (var i = 0; i < codes.length; i++) if (this.releasedSet[codes[i]]) return true;
    return false;
  },
  menuPressed: function (name) {
    var codes = this.MENU[name]; if (!codes) return false;
    for (var i = 0; i < codes.length; i++) if (this.pressedSet[codes[i]]) return true;
    return false;
  },
  anyPressed: function () { for (var k in this.pressedSet) if (this.pressedSet[k]) return true; return false; },
  // give `action` the single key `code`; whichever action had that key swaps to our old primary key
  rebind: function (action, code) {
    var old = this.bindings[action] ? this.bindings[action][0] : undefined;
    for (var a in this.bindings) {
      if (a === action) continue;
      var i = this.bindings[a].indexOf(code);
      if (i >= 0) {
        this.bindings[a].splice(i, 1);
        if (!this.bindings[a].length && old) this.bindings[a].push(old);
      }
    }
    this.bindings[action] = [code];
  },
  label: function (code) {
    var m = { ArrowLeft: 'LEFT', ArrowRight: 'RIGHT', ArrowUp: 'UP', ArrowDown: 'DOWN', Space: 'SPACE', Escape: 'ESC',
      ShiftLeft: 'SHIFT', ShiftRight: 'SHIFT', ControlLeft: 'CTRL', ControlRight: 'CTRL', Enter: 'ENTER',
      Backspace: 'BKSP', Tab: 'TAB', AltLeft: 'ALT', AltRight: 'ALT', Comma: ',', Period: '.', Slash: '/',
      Semicolon: ';', Quote: "'", BracketLeft: '[', BracketRight: ']', Minus: '-', Equal: '=', Backquote: '`', Backslash: '\\' };
    if (m[code]) return m[code];
    if (/^Key[A-Z]$/.test(code)) return code.slice(3);
    if (/^Digit[0-9]$/.test(code)) return code.slice(5);
    if (/^Numpad/.test(code)) return 'NUM ' + code.slice(6);
    return String(code).toUpperCase();
  },
  keysLabel: function (action) {
    var codes = this.bindings[action] || [], seen = {}, out = [];
    for (var i = 0; i < codes.length; i++) { var l = this.label(codes[i]); if (!seen[l]) { seen[l] = 1; out.push(l); } }
    return out.slice(0, 3).join(' / ');
  },
  // tester helper: pretend a key was pressed this step
  inject: function (code) { this.pressedSet[code] = true; },
  // called after every fixed update step (not during hitstop, so presses survive a freeze)
  endStep: function () { this.pressedSet = {}; this.releasedSet = {}; }
};

// ---------------------------------------------------------------- camera: a room is one screen, so the camera only shakes
Forge.Cam = {
  x: 0, y: 0, shakeAmt: 0, shakeT: 0, ox: 0, oy: 0,
  shake: function (amt) {
    amt = num(amt) * num(Forge.FEEL.shake, 1);
    if (Forge.Save.data) amt *= num(Forge.Save.data.shake, 1);
    this.shakeAmt = Math.max(this.shakeAmt, amt); this.shakeT = 1;
  },
  update: function (dt) {
    if (this.shakeAmt > 0.05) {
      this.shakeT -= dt * 3.2;
      var a = this.shakeAmt * Math.max(0, this.shakeT);
      this.ox = rnd(-a, a); this.oy = rnd(-a, a);
      this.shakeAmt = lerp(this.shakeAmt, 0, dt * 4);
    } else { this.shakeAmt = 0; this.ox = this.oy = 0; }
  },
  apply: function (ctx) { ctx.translate(Math.round(this.ox), Math.round(this.oy)); }
};

// ---------------------------------------------------------------- FX: particles, rings, floating text, flash, hitstop
Forge.FX = {
  parts: [], floats: [], rings: [],
  flashA: 0, flashCol: '#ffffff', hitstop: 0, slowmo: 0, slowScale: 1, max: 800,

  clear: function () {
    this.parts.length = 0; this.floats.length = 0; this.rings.length = 0;
    this.flashA = 0; this.hitstop = 0; this.slowmo = 0;
  },
  add: function (p) {
    if (this.parts.length >= this.max) this.parts.shift();
    p.x = num(p.x); p.y = num(p.y);
    p.t = 0; p.life = p.life || 0.5;
    p.vx = num(p.vx); p.vy = num(p.vy);
    p.g = p.g === undefined ? 900 : p.g;
    p.drag = p.drag === undefined ? 0.9 : p.drag;
    p.size = p.size || 3; p.col = p.col || '#aaffee'; p.kind = p.kind || 'dot';
    p.spin = p.spin || 0; p.rot = p.rot || 0;
    p.fade = p.fade === undefined ? 1 : p.fade;
    p.glow = p.glow === undefined ? 1 : p.glow;
    this.parts.push(p);
  },
  burst: function (x, y, n, opts) {
    opts = opts || {};
    for (var i = 0; i < n; i++) {
      var spread = opts.spread === undefined ? 3.14 : opts.spread;
      var a = opts.ang === undefined ? rnd(0, 6.2832) : opts.ang + rnd(-spread, spread);
      var sp = rnd(opts.spMin === undefined ? 40 : opts.spMin, opts.spMax === undefined ? 260 : opts.spMax);
      this.add({
        x: x + rnd(-3, 3), y: y + rnd(-3, 3), vx: Math.cos(a) * sp, vy: Math.sin(a) * sp,
        life: rnd(opts.lifeMin === undefined ? 0.25 : opts.lifeMin, opts.lifeMax === undefined ? 0.7 : opts.lifeMax),
        size: rnd(opts.sizeMin === undefined ? 1.5 : opts.sizeMin, opts.sizeMax === undefined ? 4 : opts.sizeMax),
        col: opts.cols ? pick(opts.cols) : (opts.col || '#bfffee'),
        g: opts.g === undefined ? 500 : opts.g, drag: opts.drag === undefined ? 0.86 : opts.drag,
        kind: opts.kind || 'spark', spin: rnd(-9, 9), glow: opts.glow
      });
    }
  },
  dust: function (x, y, n, col) {
    for (var i = 0; i < n; i++) {
      this.add({ x: x + rnd(-12, 12), y: y, vx: rnd(-80, 80), vy: rnd(-100, -10),
        life: rnd(0.3, 0.75), size: rnd(2, 6), col: col || '#7f9fae', g: 140, drag: 0.8, kind: 'dust', glow: 0 });
    }
  },
  ring: function (x, y, r0, r1, life, col, w) {
    this.rings.push({ x: num(x), y: num(y), r0: r0, r1: r1, t: 0, life: life || 0.35, col: col || '#ffffff', w: w || 3 });
  },
  text: function (x, y, str, col, size) {
    this.floats.push({ x: num(x), y: num(y), s: String(str), col: col || '#ffffff', t: 0, life: 0.85, size: size || 16, vy: -50 });
  },
  flash: function (a, col) { this.flashA = Math.max(this.flashA, a); this.flashCol = col || '#ffffff'; },
  // freeze the world for t seconds (scaled by FEEL.hitstopMs / 55 so one number tunes every freeze)
  stop: function (t) { this.hitstop = Math.max(this.hitstop, num(t) * num(Forge.FEEL.hitstopMs, 55) / 55); },
  slow: function (t, scale) { this.slowmo = Math.max(this.slowmo, t); this.slowScale = scale || 0.35; },

  update: function (dt) {
    var i, p;
    for (i = this.parts.length - 1; i >= 0; i--) {
      p = this.parts[i]; p.t += dt;
      if (p.t >= p.life) { this.parts.splice(i, 1); continue; }
      p.vy += p.g * dt;
      var d = Math.pow(p.drag, dt * 60);
      p.vx *= d; p.vy *= d;
      p.x += p.vx * dt; p.y += p.vy * dt; p.rot += p.spin * dt;
    }
    for (i = this.rings.length - 1; i >= 0; i--) {
      var r = this.rings[i]; r.t += dt; if (r.t >= r.life) this.rings.splice(i, 1);
    }
    for (i = this.floats.length - 1; i >= 0; i--) {
      var f = this.floats[i]; f.t += dt; f.y += f.vy * dt; f.vy *= 0.9;
      if (f.t >= f.life) this.floats.splice(i, 1);
    }
    if (this.flashA > 0) this.flashA = Math.max(0, this.flashA - dt * 3.4);
  },

  draw: function (ctx) {
    var i, p;
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (i = 0; i < this.parts.length; i++) {
      p = this.parts[i];
      var k = 1 - p.t / p.life;
      var a = p.fade ? k : 1;
      ctx.globalAlpha = clamp(a, 0, 1);
      if (p.kind === 'glow' || p.kind === 'spark') {
        var r = Math.max(0.6, p.size * (p.kind === 'glow' ? (1.4 + k) : 1)) * 2.0;
        var g = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, r);
        g.addColorStop(0, p.col); g.addColorStop(0.45, p.col); g.addColorStop(1, 'rgba(0,0,0,0)');
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(p.x, p.y, r, 0, 6.2832); ctx.fill();
      } else if (p.kind === 'shard') {
        ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.rot);
        ctx.fillStyle = p.col; ctx.fillRect(-p.size, -p.size * 0.32, p.size * 2, p.size * 0.64);
        ctx.restore();
      } else if (p.kind === 'dust') {
        ctx.globalCompositeOperation = 'source-over';
        ctx.globalAlpha = clamp(a * 0.45, 0, 1);
        ctx.fillStyle = p.col;
        ctx.beginPath(); ctx.arc(p.x, p.y, p.size * (1.5 - k * 0.5), 0, 6.2832); ctx.fill();
        ctx.globalCompositeOperation = 'lighter';
      } else {
        ctx.fillStyle = p.col; ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(0.4, p.size * k), 0, 6.2832); ctx.fill();
      }
    }
    for (i = 0; i < this.rings.length; i++) {
      var rr = this.rings[i]; var t = rr.t / rr.life;
      ctx.globalAlpha = (1 - t) * 0.9;
      ctx.strokeStyle = rr.col; ctx.lineWidth = Math.max(0.5, rr.w * (1 - t * 0.6));
      ctx.beginPath(); ctx.arc(rr.x, rr.y, Math.max(0.1, lerp(rr.r0, rr.r1, t)), 0, 6.2832); ctx.stroke();
    }
    ctx.restore();
    for (i = 0; i < this.floats.length; i++) {
      var f = this.floats[i]; var kk = 1 - f.t / f.life;
      ctx.save(); ctx.globalAlpha = clamp(kk * 1.5, 0, 1);
      txt(ctx, f.s, f.x, f.y, { size: f.size, col: f.col, align: 'center', weight: '700', stroke: 'rgba(0,0,0,0.8)' });
      ctx.restore();
    }
  },
  drawFlash: function (ctx) {
    if (this.flashA <= 0.002) return;
    ctx.save(); ctx.globalAlpha = clamp(this.flashA, 0, 1);
    ctx.fillStyle = this.flashCol; ctx.fillRect(0, 0, VW, VH); ctx.restore();
  }
};

// ---------------------------------------------------------------- audio (procedural WebAudio, no files)
Forge.Audio = {
  ctx: null, master: null, sfxBus: null, musicBus: null,
  musicVol: 0.55, sfxVol: 0.8, enabled: true, _noise: null,
  _musicTimer: null, _step: 0, _nextTime: 0, _mode: null, _track: null,

  init: function () {
    try {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) { this.enabled = false; return false; }
      this.ctx = new AC();
      this.master = this.ctx.createGain(); this.master.gain.value = 0.85; this.master.connect(this.ctx.destination);
      this.sfxBus = this.ctx.createGain(); this.sfxBus.gain.value = this.sfxVol; this.sfxBus.connect(this.master);
      this.musicBus = this.ctx.createGain(); this.musicBus.gain.value = this.musicVol * 0.5; this.musicBus.connect(this.master);
      var len = Math.floor(this.ctx.sampleRate * 1.0);
      var buf = this.ctx.createBuffer(1, len, this.ctx.sampleRate);
      var d = buf.getChannelData(0);
      for (var i = 0; i < len; i++) d[i] = Math.random() * 2 - 1;
      this._noise = buf;
      return true;
    } catch (e) { this.enabled = false; return false; }
  },
  unlock: function () {
    if (!this.ctx) { if (!this.init()) return; }
    if (this.ctx.state === 'suspended') { try { this.ctx.resume(); } catch (e) {} }
    if (this._wanted && !this._musicTimer) this.playMusic(this._wanted);
  },
  setVolumes: function (music, sfx) {
    this.musicVol = music; this.sfxVol = sfx;
    if (this.musicBus) this.musicBus.gain.value = music * 0.5;
    if (this.sfxBus) this.sfxBus.gain.value = sfx;
  },
  _env: function (node, t, a, d, peak) {
    try {
      node.gain.cancelScheduledValues(t);
      node.gain.setValueAtTime(0.0001, t);
      node.gain.exponentialRampToValueAtTime(Math.max(0.0002, peak), t + a);
      node.gain.exponentialRampToValueAtTime(0.0001, t + a + d);
    } catch (e) {}
  },
  tone: function (o) {
    if (!this.ctx || !this.enabled) return;
    try {
      var t = this.ctx.currentTime + (o.delay || 0);
      var osc = this.ctx.createOscillator();
      osc.type = o.type || 'sine';
      osc.frequency.setValueAtTime(Math.max(20, num(o.f, 440)), t);
      if (o.f2) osc.frequency.exponentialRampToValueAtTime(Math.max(20, o.f2), t + (o.dur || 0.2));
      var g = this.ctx.createGain();
      this._env(g, t, o.atk || 0.006, o.dur || 0.2, o.gain === undefined ? 0.3 : o.gain);
      var out = g;
      if (o.filter) {
        var bq = this.ctx.createBiquadFilter();
        bq.type = o.filter; bq.frequency.value = o.fc || 900; bq.Q.value = o.q || 1;
        g.connect(bq); out = bq;
      }
      osc.connect(g); out.connect(o.bus || this.sfxBus);
      osc.start(t); osc.stop(t + (o.dur || 0.2) + (o.atk || 0.006) + 0.06);
    } catch (e) {}
  },
  noise: function (o) {
    if (!this.ctx || !this.enabled || !this._noise) return;
    try {
      var t = this.ctx.currentTime + (o.delay || 0);
      var src = this.ctx.createBufferSource(); src.buffer = this._noise;
      src.playbackRate.value = o.rate || 1;
      var bq = this.ctx.createBiquadFilter();
      bq.type = o.filter || 'bandpass';
      bq.frequency.setValueAtTime(Math.max(40, o.fc || 1200), t);
      if (o.fc2) bq.frequency.exponentialRampToValueAtTime(Math.max(40, o.fc2), t + (o.dur || 0.2));
      bq.Q.value = o.q || 1.2;
      var g = this.ctx.createGain();
      this._env(g, t, o.atk || 0.005, o.dur || 0.2, o.gain === undefined ? 0.25 : o.gain);
      src.connect(bq); bq.connect(g); g.connect(o.bus || this.sfxBus);
      src.start(t); src.stop(t + (o.dur || 0.2) + 0.12);
    } catch (e) {}
  },

  // Default sound effects. content/config.js `sfx: { name: function (Audio) {...} }` replaces any of them.
  SFX: {
    shoot: function (A) { A.tone({ f: 760, f2: 300, dur: 0.09, type: 'square', gain: 0.05 }); A.noise({ fc: 3000, fc2: 1200, dur: 0.06, gain: 0.06, q: 0.7 }); },
    dash: function (A) { A.noise({ fc: 2800, fc2: 480, dur: 0.22, gain: 0.18, q: 0.7 }); A.tone({ f: 720, f2: 220, dur: 0.18, type: 'sawtooth', gain: 0.09 }); },
    hit: function (A) { A.noise({ fc: 1600, fc2: 300, dur: 0.12, gain: 0.2 }); A.tone({ f: 190, f2: 70, dur: 0.13, type: 'square', gain: 0.13 }); },
    kill: function (A) { A.noise({ fc: 900, fc2: 110, dur: 0.3, gain: 0.24, filter: 'lowpass' }); A.tone({ f: 320, f2: 90, dur: 0.28, type: 'triangle', gain: 0.15 }); },
    hurt: function (A) { A.tone({ f: 250, f2: 66, dur: 0.32, type: 'sawtooth', gain: 0.22, filter: 'lowpass', fc: 900 }); A.noise({ fc: 700, fc2: 110, dur: 0.28, gain: 0.18, filter: 'lowpass' }); },
    pick: function (A) { A.tone({ f: 900, dur: 0.08, type: 'triangle', gain: 0.14 }); A.tone({ f: 1350, dur: 0.12, type: 'triangle', gain: 0.12, delay: 0.055 }); },
    heal: function (A) { [523, 659, 784, 1046].forEach(function (f, i) { A.tone({ f: f, dur: 0.22, type: 'sine', gain: 0.15, delay: i * 0.07 }); }); },
    ui: function (A) { A.tone({ f: 640, dur: 0.055, type: 'square', gain: 0.07 }); },
    uiBig: function (A) { A.tone({ f: 420, f2: 800, dur: 0.15, type: 'triangle', gain: 0.13 }); },
    lock: function (A) { A.tone({ f: 120, f2: 60, dur: 0.3, type: 'square', gain: 0.18, filter: 'lowpass', fc: 600 }); A.noise({ fc: 500, fc2: 120, dur: 0.2, gain: 0.14, filter: 'lowpass' }); },
    unlock: function (A) { [523, 784, 1046].forEach(function (f, i) { A.tone({ f: f, dur: 0.3, type: 'triangle', gain: 0.13, delay: i * 0.08 }); }); },
    spawn: function (A) { A.tone({ f: 200, f2: 520, dur: 0.22, type: 'sine', gain: 0.08 }); },
    telegraph: function (A) { A.tone({ f: 330, f2: 520, dur: 0.18, type: 'square', gain: 0.06 }); },
    death: function (A) { A.tone({ f: 300, f2: 55, dur: 1.1, type: 'sawtooth', gain: 0.2, filter: 'lowpass', fc: 700 }); A.noise({ fc: 500, fc2: 70, dur: 1.0, gain: 0.15, filter: 'lowpass' }); },
    roar: function (A) { A.tone({ f: 95, f2: 42, dur: 1.2, type: 'sawtooth', gain: 0.28, filter: 'lowpass', fc: 420 }); A.noise({ fc: 320, fc2: 55, dur: 1.1, gain: 0.22, filter: 'lowpass' }); },
    bossHit: function (A) { A.tone({ f: 150, f2: 58, dur: 0.18, type: 'square', gain: 0.18, filter: 'lowpass', fc: 1500 }); A.noise({ fc: 1900, fc2: 400, dur: 0.15, gain: 0.18 }); },
    slam: function (A) { A.tone({ f: 90, f2: 40, dur: 0.35, type: 'sine', gain: 0.3 }); A.noise({ fc: 260, fc2: 60, dur: 0.3, gain: 0.2, filter: 'lowpass' }); },
    victory: function (A) { [523, 659, 784, 1046, 1318].forEach(function (f, i) { A.tone({ f: f, dur: 0.6, type: 'triangle', gain: 0.15, delay: i * 0.14 }); }); },
    levelup: function (A) { [392, 587, 784].forEach(function (f, i) { A.tone({ f: f, dur: 0.5, type: 'sine', gain: 0.14, delay: i * 0.1 }); }); }
  },
  sfx: function (name) {
    if (!this.ctx || !this.enabled) return;
    var over = Forge.content.config && Forge.content.config.sfx;
    var fn = (over && over[name]) || this.SFX[name];
    if (fn) { try { fn(this); } catch (e) {} }
  },

  // ---- music: a tiny step sequencer. Track names come from the level's `music`; defined in config `music`.
  TRACKS: {
    title: { bpm: 82, root: 55, scale: [0, 3, 5, 7, 10], pad: 'triangle', arp: [0, 2, 4, 2], drums: 0 },
    play:  { bpm: 106, root: 49, scale: [0, 2, 3, 7, 8], pad: 'sawtooth', arp: [0, 3, 2, 4], drums: 1 },
    boss:  { bpm: 150, root: 41, scale: [0, 1, 5, 6, 8], pad: 'sawtooth', arp: [0, 4, 2, 4], drums: 2 },
    win:   { bpm: 96, root: 60, scale: [0, 4, 7, 11, 12], pad: 'triangle', arp: [0, 2, 4, 3], drums: 0 }
  },
  playMusic: function (mode) {
    if (!this.ctx) { this._wanted = mode; return; }
    if (this._mode === mode && this._musicTimer) return;
    this.stopMusic();
    var tracks = (Forge.content.config && Forge.content.config.music) || {};
    this._mode = mode;
    this._track = tracks[mode] || this.TRACKS[mode] || this.TRACKS.play;
    this._step = 0;
    this._nextTime = this.ctx.currentTime + 0.12;
    var self = this;
    this._musicTimer = setInterval(function () { self._tick(); }, 40);
  },
  stopMusic: function () {
    if (this._musicTimer) { clearInterval(this._musicTimer); this._musicTimer = null; }
    this._mode = null; this._wanted = null;
  },
  _tick: function () {
    if (!this.ctx || !this._track) return;
    var spb = 60 / this._track.bpm / 4;
    var guard = 0;
    while (this._nextTime < this.ctx.currentTime + 0.25 && guard++ < 32) {
      this._playStep(this._step, this._nextTime, this._track);
      this._step = (this._step + 1) % 32;
      this._nextTime += spb;
    }
  },
  _note: function (semi, base) { return base * Math.pow(2, semi / 12); },
  _playStep: function (s, t, tr) {
    var self = this;
    var delay = Math.max(0, t - this.ctx.currentTime);
    var bar = Math.floor(s / 16) % 2;
    if (s % 4 === 0) {
      var bs = tr.scale[(Math.floor(s / 8) + bar) % tr.scale.length];
      this.tone({ f: this._note(bs, tr.root), dur: 0.34, type: 'triangle', gain: 0.3, delay: delay, bus: this.musicBus });
    }
    if (s % 16 === 0) {
      [0, 2, 4].forEach(function (iv) {
        self.tone({ f: self._note(tr.scale[iv % tr.scale.length] + 12, tr.root * 2), dur: 1.7, type: tr.pad,
          gain: 0.05, atk: 0.45, delay: delay, bus: self.musicBus, filter: 'lowpass', fc: 1500, q: 0.6 });
      });
    }
    if (s % 2 === 0) {
      var idx = tr.arp[Math.floor(s / 2) % tr.arp.length];
      var oct = (s % 16 >= 8) ? 24 : 12;
      this.tone({ f: this._note(tr.scale[idx % tr.scale.length] + oct, tr.root), dur: 0.15, type: 'square',
        gain: 0.04, delay: delay, bus: this.musicBus, filter: 'lowpass', fc: 2800 });
    }
    if (tr.drums > 0) {
      if (s % 8 === 0) this.tone({ f: 125, f2: 42, dur: 0.15, type: 'sine', gain: tr.drums > 1 ? 0.38 : 0.26, delay: delay, bus: this.musicBus });
      if (s % 8 === 4) this.noise({ fc: 1900, fc2: 700, dur: 0.11, gain: 0.1, delay: delay, bus: this.musicBus });
      if (tr.drums > 1 && s % 2 === 1) this.noise({ fc: 6800, dur: 0.03, gain: 0.04, delay: delay, bus: this.musicBus, filter: 'highpass' });
    }
  }
};

// ---------------------------------------------------------------- save (localStorage; works from file://)
Forge.Save = {
  key: 'forge.game.save.v1', data: null,
  defaults: function () { return { music: 0.55, sfx: 0.8, shake: 1, keys: null, bestScore: 0, bestFloor: 0, bestRooms: 0, bestKills: 0, bestTime: 0, runs: 0, wins: 0 }; },
  load: function () {
    var d = this.defaults();
    try {
      var raw = window.localStorage.getItem(this.key);
      if (raw) { var o = JSON.parse(raw); for (var k in o) if (o[k] !== undefined) d[k] = o[k]; }
    } catch (e) {}
    d.music = clamp(d.music, 0, 1); d.sfx = clamp(d.sfx, 0, 1); d.shake = clamp(d.shake, 0, 1);
    this.data = d;
    return d;
  },
  write: function () { try { window.localStorage.setItem(this.key, JSON.stringify(this.data)); } catch (e) {} },
  reset: function () {
    this.data = this.defaults();
    try { window.localStorage.removeItem(this.key); } catch (e) {}
    Forge.Input.resetBindings();
    this.write();
  }
};

// ---------------------------------------------------------------- fades: always finish (rule 3)
// A fade runs on the kit's own clock (the fixed update). It has a hard duration, and its callback runs exactly
// once even if the callback throws. Nothing waits on animation frames, CSS or events that might never come.
Forge.Fade = {
  a: 0, from: 0, goal: 0, t: 0, dur: 0, cb: null,
  to: function (goal, dur, cb) {
    if (this.cb) this._finishCb();                        // never strand an earlier callback
    this.from = this.a; this.goal = goal; this.t = 0; this.dur = Math.max(0.05, num(dur, 0.3)); this.cb = cb || null;
  },
  _finishCb: function () {
    var cb = this.cb; this.cb = null;
    if (cb) { try { cb(); } catch (e) { Forge.err('fade callback: ' + e); } }
  },
  update: function (dt) {
    if (this.dur <= 0) return;
    this.t += dt;
    var k = Math.min(1, this.t / this.dur);
    this.a = lerp(this.from, this.goal, k);
    if (k >= 1) { this.dur = 0; this.a = this.goal; this._finishCb(); }
  },
  // fade out, run fn, fade back in. If anything goes wrong the screen still ends up visible.
  transition: function (fn, outS, inS) {
    var self = this;
    this.to(1, outS === undefined ? 0.22 : outS, function () {
      try { fn(); } catch (e) { Forge.err('transition: ' + e); }
      self.to(0, inS === undefined ? 0.3 : inS);
    });
  },
  cancel: function () { this.cb = null; this.dur = 0; this.a = 0; this.goal = 0; },
  busyOut: function () { return this.dur > 0 && this.goal === 1; },
  draw: function (ctx) {
    if (this.a <= 0.003) return;
    ctx.save(); ctx.globalAlpha = clamp(this.a, 0, 1); ctx.fillStyle = '#000'; ctx.fillRect(0, 0, VW, VH); ctx.restore();
  }
};

// ---------------------------------------------------------------- main loop: fixed timestep
Forge.Loop = {
  last: 0, acc: 0, step: 1 / 60, fps: 60, frames: 0, running: false, _fpsT: 0, _fpsN: 0,
  start: function (update, render) {
    this.last = performance.now(); this.running = true;
    var self = this;
    function frame(now) {
      if (!self.running) return;
      var dt = (now - self.last) / 1000; self.last = now;
      if (!(dt > 0)) dt = 0; if (dt > 0.25) dt = 0.25;
      self._fpsN++; self._fpsT += dt;
      if (self._fpsT >= 0.5) { self.fps = Math.round(self._fpsN / self._fpsT); self._fpsN = 0; self._fpsT = 0; }
      self.acc += dt;
      var guard = 0;
      while (self.acc >= self.step && guard < 6) {
        try { update(self.step); } catch (e) { Forge.err('update: ' + (e && e.stack || e)); }
        self.acc -= self.step; guard++;
      }
      if (guard >= 6) self.acc = 0;
      try { render(dt); } catch (e) { Forge.err('render: ' + (e && e.stack || e)); }
      self.frames++;
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }
};

/* ============================================================
   FORGE top-down kit - actors.js
   The player (move, aim, shoot, dash), enemy behaviours (chaser,
   shooter, charger, turret, swarm, splitter), projectiles, pickups,
   upgrades, doors and room flow, and the NaN guard.
   Every feel number comes from Forge.FEEL.
   ============================================================ */
"use strict";

// Defaults for each enemy behaviour. content/enemies.js data is merged over these.
Forge.BEHAVIOURS = {
  chaser:   { w: 26, h: 26, hp: 3, speed: 80, dmg: 1, score: 15, kb: 260, cost: 1 },
  shooter:  { w: 26, h: 26, hp: 3, speed: 62, dmg: 1, score: 25, kb: 220, cost: 1.5, near: 170, far: 300, coolS: [1.5, 2.3], chargeS: 0.7,
              shot: { speed: 210, count: 1, spread: 0.28, life: 2.8, dmg: 1, size: 6 } },
  charger:  { w: 32, h: 32, hp: 4, speed: 62, dmg: 1, score: 25, kb: 200, cost: 2, sight: 340, windS: 0.6, chargeSpeed: 430, chargeS: 0.55, recoverS: 0.9, coolS: 1.2 },
  turret:   { w: 30, h: 30, hp: 5, speed: 0, dmg: 0, score: 30, kb: 0, cost: 2, pattern: 'aim', coolS: [1.7, 2.5], chargeS: 0.6, count: 1, spread: 0.3,
              rotate: 0.9, shot: { speed: 200, life: 3.2, dmg: 1, size: 6 } },
  swarm:    { w: 16, h: 16, hp: 1, speed: 125, dmg: 1, score: 5, kb: 300, cost: 1.5, group: 4, wobble: 1 },
  splitter: { w: 38, h: 38, hp: 4, speed: 58, dmg: 1, score: 30, kb: 220, cost: 2, split: { n: 2, kind: null } }
};
Forge.BEHAVIOUR_ALIASES = { walker: 'chaser', flyer: 'swarm', hopper: 'swarm', blob: 'splitter' };

Forge.enemyDef = function (kind) {
  var raw = Forge.content.enemies[kind];
  if (!raw) return null;
  if (raw._def) return raw._def;
  var bn = raw.behavior || raw.behaviour || 'chaser';
  bn = Forge.BEHAVIOUR_ALIASES[bn] || bn;
  if (!Forge.BEHAVIOURS[bn]) { Forge.warnings.push('enemy "' + kind + '" has an unknown behavior "' + bn + '" (using chaser)'); bn = 'chaser'; }
  var b = Forge.BEHAVIOURS[bn], d = {}, k;
  for (k in b) d[k] = b[k];
  for (k in raw) if (k !== '_def') d[k] = raw[k];
  if (raw.shot) { d.shot = {}; for (k in b.shot || {}) d.shot[k] = b.shot[k]; for (k in raw.shot) d.shot[k] = raw.shot[k]; }
  d.behavior = bn; d.kind = kind;
  raw._def = d;
  return d;
};

// ---------------------------------------------------------------- upgrades
// content/upgrades.js `Forge.content.upgrades = [ { id, name, desc, rarity, max, effect: { damage: '+1', rate: '*1.2', heal: 2 } } ]`
// effect values: 5 or '+5' add, '*1.2' multiply, '=3' set. stats: damage rate range shots pierce size speed maxHp magnet dashCd
// heal (hp now). A function `apply(player, stats)` may do anything else.
Forge.DEFAULT_UPGRADES = [
  { id: 'sharp', name: 'SHARP BOLTS', desc: '+1 damage', rarity: 'common', effect: { damage: '+1' }, color: '#ffd166' },
  { id: 'quick', name: 'QUICK HANDS', desc: 'shoot 25% faster', rarity: 'common', effect: { rate: '*1.25' }, color: '#7dffd8' },
  { id: 'long', name: 'LONG SHOT', desc: 'bolts fly 30% farther', rarity: 'common', effect: { range: '*1.3' }, color: '#9fc6ff' },
  { id: 'boots', name: 'LIGHT BOOTS', desc: 'move 12% faster', rarity: 'common', effect: { speed: '*1.12' }, color: '#c6ff9f' },
  { id: 'heart', name: 'HEART JAR', desc: '+1 max health, and heal 1', rarity: 'common', effect: { maxHp: '+1' }, color: '#ff7aa8' },
  { id: 'twin', name: 'TWIN SHOT', desc: 'one more bolt each shot', rarity: 'rare', max: 2, effect: { shots: '+1', damage: '*0.9' }, color: '#ffb36b' },
  { id: 'pierce', name: 'PIERCING', desc: 'bolts pass through 1 enemy', rarity: 'rare', max: 3, effect: { pierce: '+1' }, color: '#d49bff' },
  { id: 'magnet', name: 'MAGNET', desc: 'gold and hearts come to you', rarity: 'common', effect: { magnet: '+70' }, color: '#ffe08a' },
  { id: 'dash', name: 'FLICKER', desc: 'dash recharges 30% faster', rarity: 'common', effect: { dashCd: '*0.7' }, color: '#7dffd8' },
  { id: 'big', name: 'HEAVY ROUNDS', desc: 'bigger bolts, +1 damage, shoot slower', rarity: 'rare', effect: { damage: '+1', size: '*1.4', rate: '*0.9' }, color: '#ff8a6a' }
];
Forge.upgradePool = function () {
  var u = Forge.content.upgrades;
  return (u && u.length) ? u : Forge.DEFAULT_UPGRADES;
};
Forge.statOp = function (cur, op) {
  if (typeof op === 'number') return cur + op;
  var s = String(op), v = parseFloat(s.slice(1));
  if (!isFinite(v)) { Forge.err('upgrade effect "' + op + '" is not a number'); return cur; }
  if (s[0] === '*') return cur * v;
  if (s[0] === '=') return v;
  return cur + (s[0] === '+' ? v : parseFloat(s));
};

Forge.Actors = {
  player: null, enemies: [], bolts: [], bullets: [], pickups: [], zones: [], boss: null, room: null, floor: null,
  uid: 0, clearT: 0, stats: null, _lastGood: null,

  // ---------------------------------------------------------------- setup
  playerStart: function () {
    var pc = Forge.cfg('player', {}), st = this.baseStats();
    var maxHp = num(pc.maxHp, 5);
    return { x: 480, y: 270, w: num(pc.w, 22), h: num(pc.h, 22), vx: 0, vy: 0, hp: maxHp, maxHp: maxHp, face: 0, aim: 0, dead: false,
      invuln: 0, hurtT: 0, cd: 0, dashT: 0, dashCd: 0, dashX: 1, dashY: 0, animT: 0, shootT: 0, st: st, ups: [], gold: 0 };
  },
  baseStats: function () {
    var pc = Forge.cfg('player', {});
    return { damage: num(pc.damage, 1), rate: 1, range: 1, shots: 1, pierce: 0, size: 1, speed: 1, magnet: 70, dashCd: 1 };
  },

  // a new run: a fresh player and floor `fi`
  newRun: function (fi) {
    this.player = this.playerStart();
    this.player.runUps = [];
    this.startFloor(fi, true);
  },
  startFloor: function (fi, fresh) {
    var G = Forge.Game, F = Forge.World.buildFloor(fi, G.runSeed + fi * 31);
    this.floor = F;
    this.enemies.length = this.bolts.length = this.bullets.length = this.pickups.length = this.zones.length = 0;
    this.boss = null;
    Forge.FX.clear();
    this.enterRoom(F.start, null);
  },

  // put the player in room R (coming through door `from` of that room, or at the middle)
  enterRoom: function (R, from) {
    var p = this.player, W = Forge.World;
    this.room = R; R.visited = true; R.t = 0;
    this.enemies.length = this.bolts.length = this.bullets.length = this.zones.length = 0;
    this.boss = null;
    if (from) { var e = W.entryPoint(from); p.x = e.x; p.y = e.y; } else { p.x = Forge.VW / 2; p.y = Forge.VH / 2; }
    p.vx = p.vy = 0; p.dashT = 0;
    R.entry = from ? { x: p.x, y: p.y } : null;
    R.locked = false; R.spawnDelay = R.kind === 'boss' ? 0 : 0.45; R.wave = -1;
    this.setDoors(R, R.cleared);
    R._cache = null;
    if (Forge.art && Forge.art.prepare) { try { Forge.art.prepare(R); } catch (ex) { Forge.err('art.prepare: ' + ex); } }
    this.syncGood(p);
    if (R.cleared && R.kind === 'exit' || (R.cleared && R.kind === 'boss' && Forge.Game.floorHasNext())) this.makePortal(R);
    if (R.kind === 'boss' && !R.cleared) { R.bossPending = true; Forge.Boss.spawn(R); R.bossPending = false; }
  },
  setDoors: function (R, open) { for (var d in R.doors) R.doors[d].open = !!open; },
  makePortal: function (R) { R.portal = { x: Forge.VW / 2, y: Forge.VH / 2, r: 22, t: 0 }; },

  // ---------------------------------------------------------------- spawning
  spawnEnemy: function (kind, x, y, opt) {
    var d = Forge.enemyDef(kind);
    if (!d) { Forge.err('spawnEnemy: unknown enemy kind "' + kind + '"'); return null; }
    opt = opt || {};
    var hp = Math.max(1, Math.ceil(num(opt.hp, d.hp) * num(Forge.FEEL.enemyHpMul, 1)));
    var sc = num(opt.scale, 1);
    var e = { id: ++this.uid, kind: kind, behavior: d.behavior, def: d, x: num(x, 480), y: num(y, 270), w: d.w * sc, h: d.h * sc,
      hp: hp, maxHp: hp, dead: false, vx: 0, vy: 0, kx: 0, ky: 0, face: rnd(0, 6.28), state: 'spawn', stateT: 0, spawnT: num(opt.spawnT, 0.75),
      hurtT: 0, t: rnd(0, 10), coolT: 0.6, vuln: 1, child: !!opt.child, ang: 0, sx: 0, sy: 0 };
    e.coolT = this.cool(d.coolS, 0.8);
    this.enemies.push(e);
    Forge.Actors.syncGood(e);
    if (!opt.quiet) { Forge.FX.ring(e.x, e.y, 4, e.w, 0.5, Forge.pal('accent'), 2); }
    return e;
  },
  cool: function (c, d) { return Array.isArray(c) ? rnd(num(c[0], d), num(c[1], c[0])) : num(c, d); },
  spawnWave: function (R, wi) {
    var wave = R.waves[wi] || [], i;
    R.wave = wi;
    for (i = 0; i < wave.length; i++) {
      var s = wave[i], d = Forge.enemyDef(s.kind);
      if (!d) continue;
      var n = d.behavior === 'swarm' ? Math.max(1, Math.floor(num(d.group, 4))) : 1;
      if (R.kind === 'first') n = Math.min(n, 3);          // the first room is gentle: a swarm there is three, not five
      for (var j = 0; j < n; j++) {
        var a = (j / n) * 6.283, r = n > 1 ? 22 : 0;
        var e = this.spawnEnemy(s.kind, s.x + Math.cos(a) * r, s.y + Math.sin(a) * r, { spawnT: 0.7 + j * 0.05 });
        if (e) Forge.World.unstick(R, e);
      }
    }
    Forge.Audio.sfx('spawn');
  },
  // fire an enemy bullet. o: x y ang speed size dmg life col
  spawnBullet: function (o) {
    if (this.bullets.length > 260) return;
    var sp = num(o.speed, 200) * num(Forge.FEEL.enemyShotMul, 1);
    this.bullets.push({ x: num(o.x), y: num(o.y), vx: Math.cos(num(o.ang)) * sp, vy: Math.sin(num(o.ang)) * sp, r: num(o.size, 6), dmg: num(o.dmg, 1),
      life: num(o.life, 3), col: o.col || Forge.pal('enemyBolt'), t: 0 });
  },
  spawnPickup: function (kind, x, y, value) {
    this.pickups.push({ kind: kind, x: num(x), y: num(y), value: num(value, 1), vx: rnd(-90, 90), vy: rnd(-90, 90), t: 0, taken: false, seed: Math.random() });
  },

  // ---------------------------------------------------------------- aim
  // the angle the player is aiming at, and whether the player is asking to shoot
  aimInfo: function () {
    var In = Forge.Input, p = this.player, m = In.mouse, F = Forge.FEEL;
    var ax = (In.isDown('aimRight') ? 1 : 0) - (In.isDown('aimLeft') ? 1 : 0), ay = (In.isDown('aimDown') ? 1 : 0) - (In.isDown('aimUp') ? 1 : 0);
    var key = In.isDown('attack');
    if (ax || ay) return { ang: this.assist(Math.atan2(ay, ax), true), fire: true };
    if (m.used) return { ang: Math.atan2(m.y - p.y, m.x - p.x), fire: key || m.down || m.click > 0 };
    // no aim key and no mouse: shoot toward the nearest enemy in front, else the way the player faces
    return { ang: this.assist(p.face, false), fire: key };
  },
  // snap to the enemy closest to the aimed direction, if one is within the assist cone
  assist: function (ang, keyAim) {
    var p = this.player, cone = num(Forge.FEEL.aimAssist, 0), best = null, bd = 1e9, i, list = this.targets();
    var reach = Forge.FEEL.attackReach * p.st.range * 1.15;
    if (!keyAim) cone = Math.max(cone, 0.9);
    if (cone <= 0) return ang;
    for (i = 0; i < list.length; i++) {
      var t = list[i], dx = t.x - p.x, dy = t.y - p.y, dist = Math.hypot(dx, dy);
      if (dist > reach || dist < 1) continue;
      var da = Math.abs(Math.atan2(Math.sin(Math.atan2(dy, dx) - ang), Math.cos(Math.atan2(dy, dx) - ang)));
      var score = da + dist / 4000;
      if (da <= cone && score < bd) { bd = score; best = t; }
    }
    return best ? Math.atan2(best.y - p.y, best.x - p.x) : ang;
  },
  targets: function () {
    var out = [], i;
    for (i = 0; i < this.enemies.length; i++) if (!this.enemies[i].dead) out.push(this.enemies[i]);
    if (this.boss && !this.boss.dead) out.push(this.boss);
    return out;
  },

  // ---------------------------------------------------------------- player
  updatePlayer: function (dt) {
    var p = this.player, In = Forge.Input, F = Forge.FEEL, R = this.room, W = Forge.World;
    p.animT += dt;
    if (p.invuln > 0) p.invuln -= dt;
    if (p.hurtT > 0) p.hurtT -= dt;
    if (p.cd > 0) p.cd -= dt;
    if (p.dashCd > 0) p.dashCd -= dt;
    if (p.dead) { p.vx *= 0.9; p.vy *= 0.9; return; }
    var mx = (In.isDown('right') ? 1 : 0) - (In.isDown('left') ? 1 : 0), my = (In.isDown('down') ? 1 : 0) - (In.isDown('up') ? 1 : 0);
    var ml = Math.hypot(mx, my); if (ml > 0) { mx /= ml; my /= ml; p.face = Math.atan2(my, mx); }
    var aim = this.aimInfo();
    p.aim = aim.ang;
    // dash
    if (Forge.cfg('abilities', {}).dash !== false && In.justPressed('dash') && p.dashCd <= 0 && p.dashT <= 0) {
      var dx = ml > 0 ? mx : Math.cos(aim.ang), dy = ml > 0 ? my : Math.sin(aim.ang);
      p.dashX = dx; p.dashY = dy; p.dashT = F.dashMs / 1000; p.dashCd = F.dashCdMs / 1000 * p.st.dashCd;
      p.invuln = Math.max(p.invuln, F.dashInvulnMs / 1000);
      Forge.Audio.sfx('dash');
      for (var i = 0; i < 8; i++) Forge.FX.add({ x: p.x, y: p.y, vx: -dx * rnd(40, 160) + rnd(-40, 40), vy: -dy * rnd(40, 160) + rnd(-40, 40), life: 0.3, size: 3, col: Forge.pal('accent'), g: 0, kind: 'glow' });
    }
    var vx, vy;
    if (p.dashT > 0) {
      p.dashT -= dt; vx = p.dashX * F.dashSpeed; vy = p.dashY * F.dashSpeed; p.vx = vx; p.vy = vy;
    } else {
      var top = F.moveSpeed * p.st.speed, ax = F.accel * dt;
      var tx = mx * top, ty = my * top;
      if (ml > 0) { p.vx = approach(p.vx, tx, ax); p.vy = approach(p.vy, ty, ax); }
      else { var sp = Math.hypot(p.vx, p.vy), dec = F.decel * dt; if (sp <= dec) { p.vx = p.vy = 0; } else { p.vx -= p.vx / sp * dec; p.vy -= p.vy / sp * dec; } }
    }
    W.move(R, p, p.vx * dt, p.vy * dt);
    // shoot
    if (aim.fire && p.cd <= 0 && p.dashT <= 0) this.shoot(aim.ang);
    // spikes
    if (R.spikes.length && p.invuln <= 0) for (var k = 0; k < R.spikes.length; k++) {
      var s = R.spikes[k];
      if (Math.abs(p.x - (s.x + s.w / 2)) < p.w / 2 + s.w / 2 - 6 && Math.abs(p.y - (s.y + s.h / 2)) < p.h / 2 + s.h / 2 - 6) { this.hurtPlayer(1, s.x + s.w / 2, s.y + s.h / 2); break; }
    }
  },
  shoot: function (ang) {
    var p = this.player, st = p.st, F = Forge.FEEL, n = Math.max(1, Math.round(st.shots)), i;
    p.cd = (F.attackMs / 1000) / Math.max(0.2, st.rate);
    p.shootT = 0.1;
    var spread = 0.16;
    for (i = 0; i < n; i++) {
      var a = ang + (n > 1 ? (i - (n - 1) / 2) * spread : 0);
      var sp = F.boltSpeed;
      this.bolts.push({ x: p.x + Math.cos(a) * 14, y: p.y + Math.sin(a) * 14, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp, ang: a, t: 0,
        life: F.attackReach * st.range / sp, dmg: st.damage, size: 6 * st.size, pierce: Math.floor(st.pierce), hit: {} });   // `hit`: this shot's own hit set (rule 2)
    }
    Forge.Audio.sfx('shoot');
    var q = Forge.FX; q.add({ x: p.x + Math.cos(ang) * 16, y: p.y + Math.sin(ang) * 16, vx: Math.cos(ang) * 80, vy: Math.sin(ang) * 80, life: 0.12, size: 3, col: Forge.pal('bolt'), g: 0, kind: 'glow' });
  },
  hurtPlayer: function (dmg, fx, fy) {
    var p = this.player, G = Forge.Game;
    if (p.dead || p.invuln > 0 || G.god || num(dmg, 1) <= 0) return false;
    p.hp = Math.max(0, p.hp - Math.floor(num(dmg, 1)));
    p.invuln = Forge.FEEL.invulnMs / 1000; p.hurtT = 0.3;
    var a = Math.atan2(p.y - num(fy, p.y), p.x - num(fx, p.x - 1)), kb = 260 * Forge.FEEL.knockback;
    p.vx = Math.cos(a) * kb; p.vy = Math.sin(a) * kb; p.dashT = 0;
    Forge.FX.flash(0.3, '#ff3050'); Forge.Cam.shake(7); Forge.FX.stop(0.07); Forge.Audio.sfx('hurt');
    Forge.FX.burst(p.x, p.y, 12, { cols: [Forge.pal('danger'), '#ffffff'], spMax: 240 });
    if (p.hp <= 0) {
      p.dead = true; G.onPlayerDeath();
      Forge.Audio.sfx('death'); Forge.Audio.stopMusic();
      Forge.FX.burst(p.x, p.y, 40, { cols: [Forge.pal('player'), '#ffffff'], spMax: 380, g: 0 });
    }
    return true;
  },
  applyUpgrade: function (up) {
    var p = this.player, st = p.st, e = up.effect || {}, k;
    for (k in e) {
      if (k === 'heal') { p.hp = Math.min(p.maxHp, p.hp + num(e.heal, 0)); continue; }
      if (k === 'maxHp') { var add = Forge.statOp(0, e.maxHp); p.maxHp = Math.max(1, p.maxHp + add); p.hp = Math.min(p.maxHp, p.hp + Math.max(0, add)); continue; }
      if (st[k] === undefined) { Forge.err('upgrade "' + up.id + '" changes an unknown stat "' + k + '"'); continue; }
      st[k] = Forge.statOp(st[k], e[k]);
      if (!isFinite(st[k])) { Forge.err('upgrade "' + up.id + '" made ' + k + ' not a number'); st[k] = Forge.Actors.baseStats()[k]; }
    }
    if (typeof up.apply === 'function') { try { up.apply(p, st); } catch (ex) { Forge.err('upgrade apply: ' + ex); } }
    p.ups.push(up.id || up.name);
    Forge.Audio.sfx('levelup');
  },

  // ---------------------------------------------------------------- combat
  // one bolt hits each target once (its own hit set), and the next bolt hits again (rule 2)
  updateBolts: function (dt) {
    var i, j, b, R = this.room, W = Forge.World;
    for (i = this.bolts.length - 1; i >= 0; i--) {
      b = this.bolts[i]; b.t += dt;
      b.x += b.vx * dt; b.y += b.vy * dt;
      var dead = b.t >= b.life || W.pointBlocked(R, b.x, b.y);
      if (!dead) {
        for (j = 0; j < this.enemies.length && !dead; j++) {
          var e = this.enemies[j];
          if (e.dead || b.hit[e.id]) continue;
          if (this.overlapCircle(b, e)) {
            b.hit[e.id] = true;
            this.damageEnemy(e, b.dmg, b.ang, b);
            if (b.pierce > 0) b.pierce--; else dead = true;
          }
        }
        var bo = this.boss;
        if (!dead && bo && !bo.dead && !b.hit['boss'] && this.overlapCircle(b, bo)) {
          b.hit['boss'] = true;
          Forge.Boss.hit(bo, b.dmg, b);
          if (b.pierce > 0) b.pierce--; else dead = true;
        }
      }
      if (dead) {
        if (b.t < b.life) Forge.FX.burst(b.x, b.y, 4, { col: Forge.pal('bolt'), spMax: 120, lifeMax: 0.3 });
        this.bolts.splice(i, 1);
      }
    }
  },
  overlapCircle: function (b, e) {
    var r = Math.max(e.w, e.h) * 0.46 + b.size;
    return dist2(b.x, b.y, e.x, e.y) < r * r;
  },
  damageEnemy: function (e, dmg, ang, bolt) {
    if (e.dead) return;
    var d = e.def, F = Forge.FEEL;
    e.hp -= num(dmg, 1) * (e.vuln || 1);
    e.hurtT = 0.14;
    var kb = num(d.kb, 200) * F.knockback;
    e.kx += Math.cos(ang) * kb; e.ky += Math.sin(ang) * kb;
    Forge.Audio.sfx('hit');
    Forge.FX.burst(e.x, e.y, 5, { cols: [Forge.pal('bolt'), '#ffffff'], spMax: 200, lifeMax: 0.35 });
    Forge.FX.text(e.x, e.y - e.h / 2, Math.round(dmg * (e.vuln || 1)), '#ffffff', 14);
    Forge.FX.stop(0.025);
    if (e.hp <= 0) this.killEnemy(e, ang);
  },
  killEnemy: function (e, ang) {
    if (e.dead) return;
    var G = Forge.Game, d = e.def, i;
    e.dead = true; e.hp = Math.max(0, e.hp);
    G.stats.kills++; G.stats.score += num(d.score, 10);
    Forge.Audio.sfx('kill'); Forge.Cam.shake(3); Forge.FX.stop(0.045);
    Forge.FX.burst(e.x, e.y, 14, { cols: [d.color || Forge.pal('enemy'), '#ffffff'], spMax: 260, g: 0 });
    Forge.FX.ring(e.x, e.y, 4, 28, 0.3, d.color || Forge.pal('enemy'), 3);
    if (!e.child && Math.random() < num(Forge.cfg('goldDropChance', 0.4), 0.4)) this.spawnPickup('gold', e.x, e.y, 1);
    else if (Math.random() < num(Forge.cfg('heartDropChance', 0.06), 0.06) && this.player.hp < this.player.maxHp) this.spawnPickup('heart', e.x, e.y, 1);
    if (d.behavior === 'splitter' && !e.child && d.split) {
      var n = Math.max(1, Math.floor(num(d.split.n, 2))), sk = d.split.kind;
      for (i = 0; i < n; i++) {
        var a = (i / n) * 6.283 + rnd(0, 1), c;
        if (sk && Forge.content.enemies[sk]) c = this.spawnEnemy(sk, e.x + Math.cos(a) * 20, e.y + Math.sin(a) * 20, { child: true, spawnT: 0.25, quiet: true });
        else c = this.spawnEnemy(e.kind, e.x + Math.cos(a) * 20, e.y + Math.sin(a) * 20, { child: true, scale: 0.6, hp: Math.max(1, Math.ceil(d.hp / 3)), spawnT: 0.25, quiet: true });
        if (c) { c.kx = Math.cos(a) * 300; c.ky = Math.sin(a) * 300; Forge.World.unstick(this.room, c); }
      }
    }
  },

  updateEnemies: function (dt) {
    var p = this.player, i, j, e, F = Forge.FEEL, R = this.room, W = Forge.World;
    for (i = 0; i < this.enemies.length; i++) {
      e = this.enemies[i];
      if (e.dead) continue;
      e.t += dt; e.stateT += dt;
      if (e.hurtT > 0) e.hurtT -= dt;
      if (e.state === 'spawn') {
        e.spawnT -= dt; if (e.spawnT <= 0) { e.state = 'idle'; e.stateT = 0; }
        continue;
      }
      var d = e.def, dx = p.x - e.x, dy = p.y - e.y, dist = Math.hypot(dx, dy) || 1, toP = Math.atan2(dy, dx);
      var spd = num(d.speed, 60) * num(F.enemySpeedMul, 1), mvx = 0, mvy = 0;
      if (!p.dead) switch (d.behavior) {
        case 'chaser': case 'splitter': mvx = dx / dist * spd; mvy = dy / dist * spd; e.face = toP; break;
        case 'swarm':
          var wob = Math.sin(e.t * 5 + e.id) * num(d.wobble, 1);
          mvx = (dx / dist + (-dy / dist) * wob * 0.7) * spd; mvy = (dy / dist + (dx / dist) * wob * 0.7) * spd; e.face = toP; break;
        case 'shooter': this.shooterAI(e, d, dist, toP, dt, spd); mvx = e.sx; mvy = e.sy; break;
        case 'charger': this.chargerAI(e, d, dist, toP, dt, spd); mvx = e.sx; mvy = e.sy; break;
        case 'turret': this.turretAI(e, d, dist, toP, dt); break;
      }
      // soft push away from neighbours so a pack does not stack on one spot
      for (j = i + 1; j < this.enemies.length; j++) {
        var o = this.enemies[j]; if (o.dead) continue;
        var ox = e.x - o.x, oy = e.y - o.y, od = Math.hypot(ox, oy), min = (e.w + o.w) * 0.5;
        if (od > 0.01 && od < min) { var push = (min - od) * 4; mvx += ox / od * push; mvy += oy / od * push; o.kx -= ox / od * push * 0.5 * dt * 60; o.ky -= oy / od * push * 0.5 * dt * 60; }
      }
      e.kx *= Math.pow(0.0009, dt); e.ky *= Math.pow(0.0009, dt);
      var hit = W.move(R, e, (mvx + e.kx) * dt, (mvy + e.ky) * dt);
      if (hit.x || hit.y) { e.hitWall = true; }
      // touching the player hurts (never while spawning)
      if (num(d.dmg, 0) > 0 && !p.dead && dist < (e.w + p.w) * 0.5 - 2 && !(e.state === 'wind')) this.hurtPlayer(d.dmg, e.x, e.y);
    }
  },
  shootFrom: function (e, d, ang) {
    var s = d.shot || {}, n = Math.max(1, Math.floor(num(d.count, num(s.count, 1)))), spread = num(d.spread, num(s.spread, 0.25));
    for (var k = 0; k < n; k++) {
      var a = ang + (n > 1 ? (k - (n - 1) / 2) * spread : 0);
      this.spawnBullet({ x: e.x + Math.cos(a) * e.w * 0.5, y: e.y + Math.sin(a) * e.h * 0.5, ang: a, speed: s.speed, size: s.size, dmg: s.dmg, life: s.life, col: d.shotColor || s.color });
    }
    Forge.Audio.sfx('shoot');
  },
  shooterAI: function (e, d, dist, toP, dt, spd) {
    e.sx = e.sy = 0;
    if (e.state === 'idle') {
      var dir = dist < d.near ? -1 : (dist > d.far ? 1 : 0), str = Math.sin(e.t * 0.9 + e.id) > 0 ? 1 : -1;
      e.sx = (Math.cos(toP) * dir + Math.cos(toP + 1.57) * str * 0.6) * spd; e.sy = (Math.sin(toP) * dir + Math.sin(toP + 1.57) * str * 0.6) * spd;
      e.face = toP; e.coolT -= dt;
      if (e.coolT <= 0 && dist < d.far + 140) { e.state = 'aim'; e.stateT = 0; e.aimAng = toP; Forge.Audio.sfx('telegraph'); }
    } else if (e.state === 'aim') {          // a short telegraph, then fire where it was aiming (the player can sidestep)
      e.face = toP; e.aimAng = toP;
      if (e.stateT >= d.chargeS) { this.shootFrom(e, d, e.aimAng); e.state = 'idle'; e.stateT = 0; e.coolT = this.cool(d.coolS, 1.8); }
    }
  },
  chargerAI: function (e, d, dist, toP, dt, spd) {
    e.sx = e.sy = 0;
    if (e.state === 'idle') {
      e.sx = Math.cos(toP) * spd; e.sy = Math.sin(toP) * spd; e.face = toP; e.coolT -= dt;
      if (dist < d.sight && e.coolT <= 0) { e.state = 'wind'; e.stateT = 0; e.ang = toP; Forge.Audio.sfx('telegraph'); }
    } else if (e.state === 'wind') {
      if (e.stateT < d.windS * 0.7) e.ang = toP;          // keeps aiming, then locks on
      e.face = e.ang;
      if (e.stateT >= d.windS) { e.state = 'charge'; e.stateT = 0; e.hitWall = false; }
    } else if (e.state === 'charge') {
      e.sx = Math.cos(e.ang) * d.chargeSpeed; e.sy = Math.sin(e.ang) * d.chargeSpeed;
      if (e.stateT >= d.chargeS || e.hitWall) {
        if (e.hitWall) { Forge.Cam.shake(4); Forge.FX.burst(e.x, e.y, 8, { col: '#ffffff', spMax: 160 }); }
        e.state = 'stun'; e.stateT = 0; e.vuln = 2; e.hitWall = false;
      }
    } else if (e.state === 'stun') {
      if (e.stateT >= d.recoverS) { e.state = 'idle'; e.stateT = 0; e.vuln = 1; e.coolT = num(d.coolS, 1.2); }
    }
  },
  turretAI: function (e, d, dist, toP, dt) {
    var s = d.shot || {}, k;
    if (e.state === 'idle') {
      e.coolT -= dt;
      if (d.pattern === 'spiral') e.face += num(d.rotate, 0.9) * dt; else e.face = toP;
      if (e.coolT <= 0) { e.state = 'aim'; e.stateT = 0; Forge.Audio.sfx('telegraph'); }
    } else if (e.state === 'aim') {
      if (d.pattern === 'aim') e.face = toP;
      if (e.stateT >= d.chargeS) {
        if (d.pattern === 'ring') { var n = Math.max(3, Math.floor(num(d.count, 8))); for (k = 0; k < n; k++) this.spawnBullet({ x: e.x, y: e.y, ang: e.face + (k / n) * 6.283, speed: s.speed, size: s.size, dmg: s.dmg, life: s.life, col: s.color }); Forge.Audio.sfx('shoot'); }
        else if (d.pattern === 'spiral') { for (k = 0; k < 3; k++) this.spawnBullet({ x: e.x, y: e.y, ang: e.face + k * 2.094, speed: s.speed, size: s.size, dmg: s.dmg, life: s.life, col: s.color }); Forge.Audio.sfx('shoot'); }
        else this.shootFrom(e, d, e.face);
        e.state = 'idle'; e.stateT = 0; e.coolT = d.pattern === 'spiral' ? 0.28 : this.cool(d.coolS, 2);
      }
    }
  },

  updateBullets: function (dt) {
    var p = this.player, W = Forge.World, R = this.room;
    for (var i = this.bullets.length - 1; i >= 0; i--) {
      var b = this.bullets[i]; b.t += dt;
      b.x += b.vx * dt; b.y += b.vy * dt;
      var gone = b.t >= b.life || W.pointBlocked(R, b.x, b.y);
      if (!gone && !p.dead) {
        var r = b.r + p.w * 0.4;
        if (dist2(b.x, b.y, p.x, p.y) < r * r) { if (this.hurtPlayer(b.dmg, b.x - b.vx, b.y - b.vy) || p.invuln > 0) gone = true; }
      }
      if (gone) this.bullets.splice(i, 1);
    }
    // telegraphed blasts (boss slams): a ring grows, then it hurts everything inside once
    for (var k = this.zones.length - 1; k >= 0; k--) {
      var z = this.zones[k]; z.t += dt;
      if (z.t >= z.delay && !z.blown) {
        z.blown = true; Forge.Audio.sfx('slam'); Forge.Cam.shake(8); Forge.FX.ring(z.x, z.y, 4, z.r, 0.4, Forge.pal('danger'), 4);
        Forge.FX.burst(z.x, z.y, 18, { cols: [Forge.pal('danger'), '#ffffff'], spMax: 300, g: 0 });
        if (!p.dead && dist2(p.x, p.y, z.x, z.y) < (z.r + p.w * 0.3) * (z.r + p.w * 0.3)) this.hurtPlayer(z.dmg, z.x, z.y);
      }
      if (z.t >= z.delay + 0.3) this.zones.splice(k, 1);
    }
  },

  // ---------------------------------------------------------------- pickups
  updatePickups: function (dt) {
    var p = this.player, R = this.room, W = Forge.World, G = Forge.Game;
    for (var i = this.pickups.length - 1; i >= 0; i--) {
      var k = this.pickups[i]; k.t += dt;
      var dx = p.x - k.x, dy = p.y - k.y, dist = Math.hypot(dx, dy) || 1;
      var magnet = (k.kind === 'gold' || (k.kind === 'heart' && p.hp < p.maxHp)) ? p.st.magnet : 0;
      if (k.t > 0.35 && dist < magnet && !p.dead) { var pull = 420; k.vx = dx / dist * pull; k.vy = dy / dist * pull; }
      else { k.vx *= Math.pow(0.02, dt); k.vy *= Math.pow(0.02, dt); }
      var nx = k.x + k.vx * dt, ny = k.y + k.vy * dt;
      if (!W.pointBlocked(R, nx, ny)) { k.x = nx; k.y = ny; }
      if (p.dead || k.t < 0.15) continue;
      if (dist < 20) {
        if (k.kind === 'heart') { if (p.hp >= p.maxHp) continue; p.hp = Math.min(p.maxHp, p.hp + k.value); Forge.Audio.sfx('heal'); Forge.FX.text(p.x, p.y - 18, '+' + k.value, Forge.pal('heal'), 16); }
        else if (k.kind === 'gold') { p.gold += k.value; G.stats.gold += k.value; G.stats.score += 5 * k.value; Forge.Audio.sfx('pick'); }
        else if (k.kind === 'upgrade') { var pool = Forge.upgradePool(), up = pool[Math.floor(Math.random() * pool.length)]; this.applyUpgrade(up); Forge.FX.text(p.x, p.y - 22, up.name, up.color || '#ffffff', 16); }
        Forge.FX.burst(k.x, k.y, 8, { col: Forge.pal('coin'), spMax: 160 });
        this.pickups.splice(i, 1);
      }
    }
  },

  // ---------------------------------------------------------------- the room: waves, doors, clearing
  updateRoom: function (dt) {
    var R = this.room, p = this.player, W = Forge.World, G = Forge.Game, d;
    R.t += dt;
    if (R.portal) { R.portal.t += dt; }
    if (!R.cleared) {
      if (R.spawnDelay > 0) { R.spawnDelay -= dt; if (R.spawnDelay <= 0) { if (R.kind === 'boss') { if (R.bossPending) { R.bossPending = false; Forge.Boss.spawn(R); } } else if (R.waves.length) this.spawnWave(R, 0); } }
      // lock the doors once the player is well inside (so nobody is shut in a doorway)
      var started = R.wave >= 0 || this.boss;
      if (started && !R.locked) {
        var inside = true;
        for (d in R.doorTiles) for (var i = 0; i < 2; i++) {
          var tx = (R.doorTiles[d][i][0] + 0.5) * Forge.TILE, ty = (R.doorTiles[d][i][1] + 0.5) * Forge.TILE;
          if (Math.hypot(p.x - tx, p.y - ty) < 70) inside = false;
        }
        if (inside) { R.locked = true; this.setDoors(R, false); Forge.Audio.sfx('lock'); Forge.Cam.shake(3); }
      }
      var alive = 0; for (var j = 0; j < this.enemies.length; j++) if (!this.enemies[j].dead) alive++;
      R.alive = alive;
      if (R.kind !== 'boss' && R.wave >= 0 && alive === 0) {
        if (R.wave + 1 < R.waves.length) this.spawnWave(R, R.wave + 1); else this.clearRoom(R);
      }
    } else R.alive = 0;
    // leaving through an open door
    if (R.cleared && !p.dead) {
      for (d in R.doors) {
        if (!R.doors[d].open || G.changing) continue;
        var out = (d === 'n' && p.y < 22) || (d === 's' && p.y > Forge.VH - 22) || (d === 'w' && p.x < 22) || (d === 'e' && p.x > Forge.VW - 22);
        if (out) { G.changeRoom(d); break; }
      }
      if (R.portal && !G.changing && dist2(p.x, p.y, R.portal.x, R.portal.y) < (R.portal.r + 8) * (R.portal.r + 8)) G.floorComplete();
    }
  },
  clearRoom: function (R) {
    var G = Forge.Game, p = this.player;
    if (R.cleared) return;
    R.cleared = true; G.stats.roomsCleared++;
    this.setDoors(R, true);
    if (R.locked) Forge.Audio.sfx('unlock');
    R.locked = false;
    Forge.FX.flash(0.12, Forge.pal('door'));
    Forge.FX.text(Forge.VW / 2, 120, Forge.cfg('text', {}).roomClear || 'ROOM CLEAR', Forge.pal('door'), 22);
    var g = 1 + Math.floor(Math.random() * 3);
    for (var i = 0; i < g; i++) this.spawnPickup('gold', Forge.VW / 2, Forge.VH / 2, 1);
    if (p.hp < p.maxHp && Math.random() < 0.3) this.spawnPickup('heart', Forge.VW / 2 + 24, Forge.VH / 2, 1);
    if (R.kind === 'exit' || (R.kind === 'boss' && G.floorHasNext())) this.makePortal(R);
  },

  // ---------------------------------------------------------------- the NaN guard (rule 1)
  // Every entity's numbers are checked every frame. A bad one is reported through Forge.err FIRST, then repaired, so a bug
  // shows up in __game.errors instead of leaving an enemy that cannot be hit.
  syncGood: function (e) { e._gx = e.x; e._gy = e.y; },
  fixNum: function (name, e, fields, fallback) {
    var bad = false;
    for (var i = 0; i < fields.length; i++) {
      var f = fields[i], v = e[f];
      if (typeof v !== 'number' || !isFinite(v)) {
        bad = true; Forge.err(name + '.' + f + ' was ' + v + ' (repaired)');
        if (f === 'x') e.x = num(e._gx, 480); else if (f === 'y') e.y = num(e._gy, 270);
        else e[f] = (fallback && fallback[f] !== undefined) ? fallback[f] : 0;
      }
    }
    return bad;
  },
  guard: function () {
    var i, e, p = this.player, R = this.room;
    if (!p || !R) return;
    this.fixNum('player', p, ['x', 'y', 'vx', 'vy', 'hp', 'maxHp', 'w', 'h'], { hp: 1, maxHp: 5, w: 22, h: 22 });
    if (p.hp > p.maxHp) p.hp = p.maxHp;
    if (Forge.World.hitsWall(R, p.x, p.y, p.w, p.h)) Forge.World.unstick(R, p);
    p._gx = p.x; p._gy = p.y;
    for (i = this.enemies.length - 1; i >= 0; i--) {
      e = this.enemies[i];
      if (e.dead) { if (e.stateT > 5 || this.enemies.length > 40) this.enemies.splice(i, 1); continue; }
      this.fixNum('enemy ' + e.kind, e, ['x', 'y', 'vx', 'vy', 'kx', 'ky', 'hp', 'maxHp', 'w', 'h', 'hurtT'], { hp: 1, maxHp: 1, w: 24, h: 24 });
      if (e.hp <= 0 && !e.dead) this.killEnemy(e, 0);
      if (e.maxHp < e.hp) e.maxHp = e.hp;
      if (Forge.World.hitsWall(R, e.x, e.y, e.w, e.h)) Forge.World.unstick(R, e);
      if (e.x < -40 || e.y < -40 || e.x > Forge.VW + 40 || e.y > Forge.VH + 40) { e.x = Forge.VW / 2; e.y = Forge.VH / 2; }
      e._gx = e.x; e._gy = e.y;
    }
    for (i = this.bolts.length - 1; i >= 0; i--) if (this.fixNum('bolt', this.bolts[i], ['x', 'y', 'vx', 'vy', 'dmg', 'life'], {})) this.bolts.splice(i, 1);
    for (i = this.bullets.length - 1; i >= 0; i--) if (this.fixNum('bullet', this.bullets[i], ['x', 'y', 'vx', 'vy', 'dmg', 'life'], {})) this.bullets.splice(i, 1);
    for (i = this.pickups.length - 1; i >= 0; i--) if (this.fixNum('pickup', this.pickups[i], ['x', 'y', 'vx', 'vy', 'value'], {})) this.pickups.splice(i, 1);
    if (this.boss) { var b = this.boss; this.fixNum('boss', b, ['x', 'y', 'hp', 'maxHp', 'w', 'h'], { hp: 1, maxHp: 1, w: 80, h: 80 }); var px = { x: b.x, y: b.y, w: b.w * 0.6, h: b.h * 0.6 }; Forge.World.unstick(R, px); b.x = px.x; b.y = px.y; b._gx = b.x; b._gy = b.y; }
  },

  // ---------------------------------------------------------------- the frame
  update: function (dt) {
    if (!this.player || !this.room) return;
    this.updatePlayer(dt);
    this.updateEnemies(dt);
    if (this.boss) Forge.Boss.update(this.boss, dt);
    this.updateBolts(dt);
    this.updateBullets(dt);
    this.updatePickups(dt);
    this.updateRoom(dt);
    this.guard();
  },

  draw: function (ctx, env) {
    var art = Forge.art, R = this.room, p = this.player, i;
    if (!R) return;
    var safe = function (fn, a, b, c) { try { fn(a, b, c); } catch (e) { Forge.err('art: ' + (e && e.message || e)); } };
    for (i = 0; i < R.spikes.length; i++) safe(function () { art.spikes(ctx, R.spikes[i], env); });
    var d;
    for (d in R.doors) safe(function () { art.door(ctx, { dir: d, tiles: R.doorTiles[d], open: R.doors[d].open, locked: R.locked, room: R }, env); });
    if (R.portal) safe(function () { art.portal(ctx, R.portal, env); });
    for (i = 0; i < this.zones.length; i++) { var z = this.zones[i]; safe(function () { art.zone(ctx, z, env); }); }
    for (i = 0; i < this.pickups.length; i++) { var pk = this.pickups[i]; safe(function () { art.pickup(ctx, pk, env); }); }
    for (i = 0; i < this.enemies.length; i++) {
      var e = this.enemies[i]; if (e.dead) continue;
      ctx.save(); ctx.globalAlpha = e.state === 'spawn' ? 0.35 + 0.4 * Math.sin(e.t * 22) * Math.sin(e.t * 22) : 1;
      safe(function () { art.enemyDraw(ctx, e, env); }); ctx.restore();
    }
    if (this.boss) { var b = this.boss; safe(function () { art.boss(ctx, b, env); }); }
    if (p) {
      var rim = Forge.cfg('rim', {});               // rule 6: a rim light keeps the player readable on any floor
      ctx.save();
      if (rim.on !== false) { ctx.shadowColor = rim.color || '#ffffff'; ctx.shadowBlur = num(rim.blur, 8); }
      if (p.invuln > 0 && !p.dead && Math.floor(p.animT * 20) % 2 === 0 && p.hurtT > 0) ctx.globalAlpha = 0.4;
      if (!p.dead || p.animT % 1 < 0.7) safe(function () { art.player(ctx, p, env); });
      ctx.restore();
    }
    for (i = 0; i < this.bolts.length; i++) { var bt = this.bolts[i]; safe(function () { art.bolt(ctx, bt, env); }); }
    for (i = 0; i < this.bullets.length; i++) { var bl = this.bullets[i]; safe(function () { art.bullet(ctx, bl, env); }); }
  }
};

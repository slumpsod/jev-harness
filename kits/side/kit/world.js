/* ============================================================
   FORGE side kit - world.js
   Levels from data (tile strings + pixel lists), tile collision,
   moving platforms. See README.md for the level format.
   ============================================================ */
"use strict";

Forge.warnings = [];          // authoring problems found while building levels (not runtime errors)

Forge.World = {
  // Tile characters understood in a level's `grid`:
  //  #  solid block        =  one-way platform (jump up through it, stand on it, S+jump drops through)
  //  ^  floor spikes       v  ceiling spikes      .  empty (a space also means empty)
  //  P  player start       C  checkpoint          X  exit        B  boss spawn
  //  *  coin               +  heal pickup
  //  any other letter/digit: an enemy kind from the level's `legend` (or content `legend`), standing on the tile's floor
  build: function (index, d) {
    var T = TILE, i, j, c, r;
    var warn = function (m) { var s = 'level ' + (index + 1) + ' (' + (d.name || '?') + '): ' + m; Forge.warnings.push(s); };
    var rows = d.grid || [];
    if (typeof rows === 'string') rows = rows.split('\n');
    rows = rows.map(function (s) { return String(s).replace(/ /g, '.'); });
    var H = rows.length, W = 0;
    for (i = 0; i < H; i++) W = Math.max(W, rows[i].length);
    if (!H || !W) { warn('grid is empty'); rows = ['.']; H = 1; W = 1; }
    for (i = 0; i < H; i++) while (rows[i].length < W) rows[i] += '.';

    var L = {
      index: index, data: d, name: d.name || ('LEVEL ' + (index + 1)), sub: d.sub || '', intro: d.intro || '',
      theme: d.theme || {}, music: d.music || 'play', dark: num(d.dark, 0), seed: num(d.seed, index + 1),
      boss: !!d.boss, cols: W, rows: H, w: W * T, h: H * T,
      solids: [], movers: [], hazards: [], pickups: [], checkpoints: [], enemyDefs: [],
      exit: null, spawn: null, bossSpawn: null, arenaMin: 0, arenaMax: W * T, floorY: H * T - 4 * T, warnings: []
    };
    var legend = {}, k;
    var gl = Forge.content.legend || {};
    for (k in gl) legend[k] = gl[k];
    for (k in (d.legend || {})) legend[k] = d.legend[k];
    var kinds = Forge.content.enemies || {};

    // ---- scan the grid for markers
    var cell = function (cc, rr) { return (cc < 0 || rr < 0 || cc >= W || rr >= H) ? '.' : rows[rr][cc]; };
    for (r = 0; r < H; r++) {
      for (c = 0; c < W; c++) {
        var ch = rows[r][c], cx = c * T + T / 2, feet = (r + 1) * T;
        if (ch === '.' || ch === '#' || ch === '=' || ch === '^' || ch === 'v') continue;
        if (ch === 'P') L.spawn = { x: cx, y: feet };
        else if (ch === 'C') L.checkpoints.push({ x: cx, y: feet, active: false });
        else if (ch === 'X') L.exit = { x: cx, y: feet, open: !d.boss };
        else if (ch === 'B') L.bossSpawn = { x: cx, y: feet };
        else if (ch === '*') L.pickups.push({ x: cx, y: r * T + T / 2, kind: 'coin', taken: false, seed: hash2(c, r) * 6 });
        else if (ch === '+') L.pickups.push({ x: cx, y: r * T + T / 2, kind: 'heal', taken: false, seed: hash2(c, r) * 6 });
        else if (legend[ch]) L.enemyDefs.push({ kind: legend[ch], x: cx, y: feet });
        else warn('unknown character "' + ch + '" at column ' + c + ', row ' + r);
      }
    }

    // ---- solid blocks: vertical runs per column, then merge neighbouring columns with identical runs
    var open = {};   // key "y0:y1" -> rect still growing to the right
    for (c = 0; c <= W; c++) {
      var seen = {};
      r = 0;
      while (c < W && r < H) {
        if (rows[r][c] !== '#') { r++; continue; }
        var y0 = r; while (r < H && rows[r][c] === '#') r++;
        var y1 = r - 1, key = y0 + ':' + y1;
        seen[key] = true;
        if (open[key] && open[key].x1 === c - 1) open[key].x1 = c;
        else open[key] = { x0: c, x1: c, y0: y0, y1: y1 };
      }
      for (key in open) {
        if (!seen[key]) {
          var o = open[key];
          // blocks that reach the bottom row extend below it so nothing can slip under the world
          var ext = o.y1 === H - 1 ? 200 : 0;
          L.solids.push({ x: o.x0 * T, y: o.y0 * T, w: (o.x1 - o.x0 + 1) * T, h: (o.y1 - o.y0 + 1) * T + ext, kind: 'tile', oneWay: false });
          delete open[key];
        }
      }
    }
    // ---- horizontal runs: one-way platforms and spikes
    for (r = 0; r < H; r++) {
      c = 0;
      while (c < W) {
        var chh = rows[r][c];
        if (chh !== '=' && chh !== '^' && chh !== 'v') { c++; continue; }
        var s0 = c; while (c < W && rows[r][c] === chh) c++;
        var wpx = (c - s0) * T;
        if (chh === '=') L.solids.push({ x: s0 * T, y: r * T, w: wpx, h: 18, kind: 'oneway', oneWay: true });
        else if (chh === '^') L.hazards.push({ x: s0 * T, y: r * T + T - 16, w: wpx, h: 16 });
        else L.hazards.push({ x: s0 * T, y: r * T, w: wpx, h: 16, hang: true });
      }
    }

    // ---- pixel lists (exact positions; may be combined with the grid)
    var list = d.platforms || [];
    for (i = 0; i < list.length; i++) {
      var p = list[i], ow = !!(p.oneway || p.oneWay);
      L.solids.push({ x: num(p.x), y: num(p.y), w: num(p.w, T), h: num(p.h, 18), kind: p.kind || (ow ? 'oneway' : 'solid'), oneWay: ow });
    }
    list = d.hazards || [];
    for (i = 0; i < list.length; i++) L.hazards.push({ x: num(list[i].x), y: num(list[i].y), w: num(list[i].w, T), h: num(list[i].h, 16), hang: !!list[i].hang });
    list = d.movers || [];
    for (i = 0; i < list.length; i++) {
      var m = list[i];
      var tile = m.col !== undefined;      // tile form: col,row,tiles + from/to in tiles
      var mv = {
        x: tile ? m.col * T : num(m.x), y: tile ? m.row * T : num(m.y), w: tile ? num(m.tiles, 2) * T : num(m.w, 2 * T), h: num(m.h, 18),
        kind: 'mover', oneWay: true, ax: (m.axis || m.ax || 'x'),
        from: tile ? num(m.from) * T : num(m.from), to: tile ? num(m.to) * T : num(m.to),
        speed: num(m.speed, 70), phase: num(m.phase, 0), dx: 0, dy: 0
      };
      L.movers.push(mv);
    }
    list = d.pickups || [];
    for (i = 0; i < list.length; i++) L.pickups.push({ x: num(list[i].x), y: num(list[i].y), kind: list[i].kind || 'coin', taken: false, seed: num(list[i].seed, i) });
    list = d.checkpoints || [];
    for (i = 0; i < list.length; i++) L.checkpoints.push({ x: num(list[i].x), y: num(list[i].y), active: false });
    list = d.spawns || [];
    for (i = 0; i < list.length; i++) {
      var sp = list[i];
      if (sp.col !== undefined) L.enemyDefs.push({ kind: sp.kind, x: sp.col * T + T / 2, y: (num(sp.row) + 1) * T });
      else L.enemyDefs.push({ kind: sp.kind, x: num(sp.x), y: num(sp.y) });
    }
    if (d.exit) L.exit = { x: num(d.exit.x), y: num(d.exit.y), open: d.exit.open === undefined ? !d.boss : !!d.exit.open };
    if (d.playerStart) L.spawn = { x: num(d.playerStart.x), y: num(d.playerStart.y) };
    if (d.bossSpawn) L.bossSpawn = { x: num(d.bossSpawn.x), y: num(d.bossSpawn.y) };
    if (d.arena) { L.arenaMin = d.arena[0] * T; L.arenaMax = d.arena[1] * T; }

    // ---- level edges: walls on both sides and a ceiling, so nothing leaves the world
    L.solids.push({ x: -60, y: -400, w: 60, h: L.h + 800, kind: 'wall', oneWay: false });
    L.solids.push({ x: L.w, y: -400, w: 60, h: L.h + 800, kind: 'wall', oneWay: false });
    L.solids.push({ x: -60, y: -300, w: L.w + 120, h: 300, kind: 'wall', oneWay: false });
    for (i = 0; i < L.movers.length; i++) L.solids.push(L.movers[i]);

    // ---- defaults and checks
    if (!L.spawn) { warn('no P (player start) marker'); L.spawn = { x: 2 * T, y: this.groundAt(L, 2 * T, 0) }; }
    L.floorY = L.bossSpawn ? L.bossSpawn.y : this.groundAt(L, L.w - 8 * T, 0);
    if (L.boss && !L.bossSpawn) { L.bossSpawn = { x: L.w - 8 * T, y: L.floorY }; }
    if (!L.exit && !L.boss) warn('no X (exit) marker');
    if (L.boss && !L.exit) L.exit = { x: 3 * T, y: L.floorY, open: false };
    for (i = 0; i < L.enemyDefs.length; i++) {
      if (!kinds[L.enemyDefs[i].kind]) { warn('unknown enemy kind "' + L.enemyDefs[i].kind + '"'); L.enemyDefs.splice(i, 1); i--; }
    }
    if (this.overlapsSolid(L.spawn.x - 10, L.spawn.y - 30, 20, 20, L.solids)) warn('the player start is inside a solid block');
    L.warnings = Forge.warnings.slice();
    return L;
  },

  // y of the first solid surface at or below `fromY` at column x (px); the level bottom if none
  groundAt: function (L, x, fromY) {
    for (var y = num(fromY, 0); y < L.h + 60; y += 4) {
      var r = { x: x - 2, y: y, w: 4, h: 4 };
      for (var i = 0; i < L.solids.length; i++) {
        var s = L.solids[i];
        if (s.kind === 'wall') continue;
        if (aabb(r, s)) return s.y;
      }
    }
    return L.h;
  },

  // ---------------------------------------------------------------- collision
  // Moves a body (x,y,w,h,vx,vy) against solids. Returns { ground, hitWall, ride, ceil }.
  moveBody: function (e, solids, dt, dropThrough) {
    var i, s, res = { ground: false, hitWall: false, ride: null, ceil: false };
    var prevBottom = e.y + e.h;
    e.x += e.vx * dt;
    for (i = 0; i < solids.length; i++) {
      s = solids[i];
      if (s.oneWay) continue;
      if (!aabb(e, s)) continue;
      if (e.vx > 0) e.x = s.x - e.w;
      else if (e.vx < 0) e.x = s.x + s.w;
      else continue;
      e.vx = 0; res.hitWall = true;
    }
    e.y += e.vy * dt;
    for (i = 0; i < solids.length; i++) {
      s = solids[i];
      if (!aabb(e, s)) continue;
      if (s.oneWay) {
        if (dropThrough) continue;
        if (e.vy < 0) continue;
        if (prevBottom > s.y + 6) continue;
        e.y = s.y - e.h; e.vy = 0; res.ground = true; res.ride = s;
      } else {
        if (e.vy > 0) { e.y = s.y - e.h; e.vy = 0; res.ground = true; res.ride = s; }
        else if (e.vy < 0) { e.y = s.y + s.h; e.vy = 0; res.ceil = true; }
      }
    }
    return res;
  },

  // is there floor a little ahead of x? (patrol edge detection)
  solidAhead: function (x, y, solids, dir) {
    var probe = { x: x + dir * 14, y: y + 6, w: 4, h: 8 }, i, s;
    for (i = 0; i < solids.length; i++) {
      s = solids[i];
      if (s.oneWay) continue;
      if (aabb(probe, s)) return true;
    }
    var under = { x: x + dir * 14, y: y + 12, w: 4, h: 10 };
    for (i = 0; i < solids.length; i++) if (aabb(under, solids[i])) return true;
    return false;
  },
  overlapsSolid: function (x, y, w, h, solids) {
    var r = { x: x, y: y, w: w, h: h };
    for (var i = 0; i < solids.length; i++) if (!solids[i].oneWay && aabb(r, solids[i])) return solids[i];
    return null;
  },
  probeGround: function (x, y, solids) {
    for (var d = 0; d < 260; d += 8) {
      var r = { x: x - 3, y: y + d, w: 6, h: 6 };
      for (var i = 0; i < solids.length; i++) if (aabb(r, solids[i])) return y + d;
    }
    return undefined;
  },
  updateMovers: function (L, dt) {
    for (var i = 0; i < L.movers.length; i++) {
      var m = L.movers[i], px = m.x, py = m.y;
      if (m.ph === undefined) m.ph = m.phase;
      m.ph += dt * m.speed / Math.max(60, Math.abs(m.to - m.from)) * 3.0;
      var k = (Math.sin(m.ph) + 1) / 2;
      k = k * k * (3 - 2 * k);
      if (m.ax === 'x') m.x = lerp(m.from, m.to, k); else m.y = lerp(m.from, m.to, k);
      m.dx = m.x - px; m.dy = m.y - py;
    }
  }
};

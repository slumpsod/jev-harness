/* ============================================================
   FORGE top-down kit - world.js
   Room templates, floors made from them with a seeded RNG, doors,
   tile collision, and the minimap data.
   A room is one 960x540 screen: 32 x 18 tiles of 30 px.
   ============================================================ */
"use strict";

Forge.warnings = [];          // authoring problems found while building floors (not runtime errors)

// Template characters (content/rooms.js grids may use these; short rows are padded with '.'):
//   #  wall block        .  floor        x  spikes (hurt on touch)
//   S  an enemy spawn point (a combat room spawns its enemies at the S points first)
//   B  where the boss starts (boss rooms)
// The kit stamps the outer wall and cuts the doors, so a template only draws the inside.
Forge.World = {
  DIRS: { n: { dx: 0, dy: -1, opp: 's' }, s: { dx: 0, dy: 1, opp: 'n' }, e: { dx: 1, dy: 0, opp: 'w' }, w: { dx: -1, dy: 0, opp: 'e' } },

  // the two tiles of each door (grid column / row) and where the player stands after coming through it
  doorTiles: function (d) {
    var GW = Forge.GW, GH = Forge.GH;
    if (d === 'n') return [[GW / 2 - 1, 0], [GW / 2, 0]];
    if (d === 's') return [[GW / 2 - 1, GH - 1], [GW / 2, GH - 1]];
    if (d === 'w') return [[0, GH / 2 - 1], [0, GH / 2]];
    return [[GW - 1, GH / 2 - 1], [GW - 1, GH / 2]];
  },
  // where a player who just came IN through door d (the door on this room's side d) stands
  entryPoint: function (d) {
    var T = Forge.TILE, VW = Forge.VW, VH = Forge.VH;
    if (d === 'n') return { x: VW / 2, y: T * 2 + 4 };
    if (d === 's') return { x: VW / 2, y: VH - T * 2 - 4 };
    if (d === 'w') return { x: T * 2 + 4, y: VH / 2 };
    return { x: VW - T * 2 - 4, y: VH / 2 };
  },

  // ---------------------------------------------------------------- templates
  // The kit's own templates; a game's content/rooms.js adds more (or replaces these with config.defaultRooms = false).
  defaultTemplates: function () {
    var G = function (fn) {
      var rows = [], y, x;
      for (y = 0; y < Forge.GH; y++) { var r = ''; for (x = 0; x < Forge.GW; x++) r += fn(x, y) || '.'; rows.push(r); }
      return rows;
    };
    var cx = 15.5, cy = 8.5;
    return [
      { name: 'open', tags: ['combat', 'start', 'exit', 'reward'], grid: G(function (x, y) { return ((x === 8 || x === 23) && (y === 5 || y === 12)) ? 'S' : ((x === 15 || x === 16) && (y === 8 || y === 9) ? 'S' : ''); }) },
      { name: 'pillars', tags: ['combat', 'exit'], grid: G(function (x, y) {
        if ((x === 8 || x === 23) && (y === 5 || y === 12)) return '#'; if ((x === 9 || x === 22) && (y === 5 || y === 12)) return '#';
        if ((x === 12 || x === 19) && (y === 3 || y === 14)) return 'S'; if ((x === 5 || x === 26) && (y === 8 || y === 9)) return 'S'; if ((x === 15 || x === 16) && y === 9) return 'S';
      }) },
      { name: 'cross', tags: ['combat', 'exit'], grid: G(function (x, y) {
        if (Math.abs(x - cx) < 1.6 && (y < 5 || y > 12) && y > 2 && y < 15) return '#';
        if (Math.abs(y - cy) < 1.1 && (x < 9 || x > 22) && x > 2 && x < 29) return '#';
        if ((x === 6 || x === 25) && (y === 4 || y === 13)) return 'S'; if ((x === 11 || x === 20) && (y === 7 || y === 10)) return 'S'; if (x === 15 && y === 8) return 'S';
      }) },
      { name: 'corners', tags: ['combat', 'exit', 'start'], grid: G(function (x, y) {
        var qx = x < 16 ? x : 31 - x, qy = y < 9 ? y : 17 - y;
        if (qx >= 4 && qx <= 7 && qy >= 3 && qy <= 5) return '#';
        if (qx === 11 && qy === 6) return 'S'; if (qx === 3 && qy === 8) return 'S'; if (qx === 14 && qy === 2) return 'S';
      }) },
      { name: 'ring', tags: ['combat', 'exit'], grid: G(function (x, y) {
        var dx = (x - cx) / 6.2, dy = (y - cy) / 3.6, d = dx * dx + dy * dy;
        if (d < 1.1 && d > 0.45 && !((x === 15 || x === 16) && y > 4 && y < 13)) return '#';
        if ((x === 5 || x === 26) && (y === 3 || y === 14)) return 'S'; if (x === 15 && y === 8) return 'S'; if ((x === 5 || x === 26) && (y === 8 || y === 9)) return 'S';
      }) },
      { name: 'columns', tags: ['combat', 'exit'], grid: G(function (x, y) {
        if (y > 3 && y < 14 && (x === 7 || x === 12 || x === 19 || x === 24) && (y % 4 === 1 || y % 4 === 2)) return '#';
        if ((x === 9 || x === 22) && (y === 4 || y === 13)) return 'S'; if ((x === 4 || x === 27) && (y === 8 || y === 9)) return 'S'; if ((x === 15 || x === 16) && (y === 4 || y === 13)) return 'S';
      }) },
      { name: 'halves', tags: ['combat', 'exit'], grid: G(function (x, y) {
        if ((x === 15 || x === 16) && (y < 6 || y > 11) && y > 2 && y < 15) return '#';
        if ((x === 6 || x === 25) && (y === 4 || y === 13)) return 'S'; if ((x === 10 || x === 21) && (y === 8 || y === 9)) return 'S'; if ((x === 4 || x === 27) && (y === 8 || y === 9)) return 'S';
      }) },
      { name: 'arena', tags: ['boss'], grid: G(function (x, y) {
        if ((x === 6 || x === 25) && (y === 4 || y === 13)) return '#';
        if (x === 15 && y === 6) return 'B';
      }) }
    ];
  },
  templates: function () {
    var out = [], c = Forge.content.rooms || [];
    if (Forge.cfg('defaultRooms', true) !== false) out = this.defaultTemplates();
    for (var i = 0; i < c.length; i++) { if (c[i] && c[i].grid) out.push(c[i]); else Forge.warnings.push('rooms[' + i + '] has no grid'); }
    return out;
  },

  // ---------------------------------------------------------------- floors
  // Build floor `index` (0-based) from Forge.content.floors[index] with a seeded RNG. Same seed, same floor.
  buildFloor: function (index, seed) {
    var floors = Forge.content.floors, def = floors[clamp(Math.floor(num(index)), 0, floors.length - 1)];
    index = Math.min(Math.max(0, Math.floor(num(index))), floors.length - 1);
    var rng = makeRNG(num(seed, 1) * 7919 + index * 104729 + 17), i, k;
    var isBoss = !!def.boss;
    var count = Math.max(isBoss ? 3 : 2, Math.floor(num(def.rooms, 5)));       // rooms, counting the start and the exit / boss room
    // 1. lay the rooms on a grid by a random walk outward from (0,0)
    var cells = [{ gx: 0, gy: 0 }], taken = { '0,0': 0 }, guard = 0;
    while (cells.length < count && guard++ < 400) {
      var from = cells[rng.int(0, cells.length - 1)], d = rng.pick(['n', 's', 'e', 'w']), D = this.DIRS[d];
      var gx = from.gx + D.dx, gy = from.gy + D.dy, key = gx + ',' + gy;
      if (taken[key] !== undefined || Math.abs(gx) > 3 || Math.abs(gy) > 2) continue;
      taken[key] = cells.length; cells.push({ gx: gx, gy: gy });
    }
    // 2. the exit / boss room is the farthest from the start (walking distance)
    var dist = {}, queue = ['0,0'], far = '0,0';
    dist['0,0'] = 0;
    while (queue.length) {
      var q = queue.shift(), qc = q.split(',').map(Number);
      for (k in this.DIRS) {
        var nk = (qc[0] + this.DIRS[k].dx) + ',' + (qc[1] + this.DIRS[k].dy);
        if (taken[nk] !== undefined && dist[nk] === undefined) { dist[nk] = dist[q] + 1; queue.push(nk); if (dist[nk] > dist[far]) far = nk; }
      }
    }
    // 3. rooms, with doors to every neighbour; the first is the start, the farthest is the exit or boss, one other may be a reward room
    var F = { index: index, def: def, seed: seed, name: def.name || ('FLOOR ' + (index + 1)), theme: def.theme || {}, rooms: [], byCell: {}, start: null, last: null, boss: isBoss };
    for (i = 0; i < cells.length; i++) {
      var R = { id: i, gx: cells[i].gx, gy: cells[i].gy, kind: 'combat', doors: {}, cleared: false, visited: false, wave: -1, waves: [], pickups: [], t: 0, floor: F };
      F.rooms.push(R); F.byCell[R.gx + ',' + R.gy] = R;
    }
    F.start = F.rooms[0];
    F.last = F.byCell[far] || F.rooms[F.rooms.length - 1];
    F.start.kind = (index === 0 && Forge.cfg('firstRoomFight', true) !== false) ? 'first' : 'start';
    F.last.kind = isBoss ? 'boss' : 'exit';
    var spare = F.rooms.filter(function (r) { return r !== F.start && r !== F.last; });
    if (def.reward !== false && spare.length >= 3) { var rw = rng.pick(spare); rw.kind = 'reward'; }
    for (i = 0; i < F.rooms.length; i++) {
      var r = F.rooms[i];
      for (k in this.DIRS) {
        var nb = F.byCell[(r.gx + this.DIRS[k].dx) + ',' + (r.gy + this.DIRS[k].dy)];
        if (nb) r.doors[k] = { to: nb.id, open: false };
      }
    }
    // 4. each room's tiles and enemies
    for (i = 0; i < F.rooms.length; i++) this.buildRoom(F, F.rooms[i], rng);
    F.minimap = F.rooms.map(function (r) { return { gx: r.gx, gy: r.gy, id: r.id }; });
    return F;
  },

  pickTemplate: function (kind, rng, def) {
    var all = this.templates(), tag = kind === 'first' ? 'start' : kind, i, pool = [];
    var allow = def && def.rooms_use;      // optional: names a floor limits itself to
    for (i = 0; i < all.length; i++) {
      var t = all[i], tags = t.tags || ['combat', 'exit'];
      if (allow && allow.indexOf(t.name) < 0) continue;
      if (tags.indexOf(tag) >= 0) for (var w = 0; w < Math.max(1, num(t.weight, 1)); w++) pool.push(t);
    }
    if (!pool.length) {            // no template carries this tag: use any combat one, then anything
      for (i = 0; i < all.length; i++) if (!all[i].tags || all[i].tags.indexOf('boss') < 0) pool.push(all[i]);
      if (!pool.length) pool = all;
      Forge.warnings.push('no room template is tagged "' + tag + '" (using another)');
    }
    return pool[rng.int(0, pool.length - 1)];
  },

  buildRoom: function (F, R, rng) {
    var GW = Forge.GW, GH = Forge.GH, T = Forge.TILE, x, y, d, i, def = F.def;
    var tpl = this.pickTemplate(R.kind, rng, def);
    R.tpl = tpl.name;
    var tiles = [];
    for (y = 0; y < GH; y++) {
      var row = String(tpl.grid[y] || ''), out = [];
      for (x = 0; x < GW; x++) out.push(row[x] === undefined || row[x] === ' ' ? '.' : row[x]);
      tiles.push(out);
    }
    // outer wall; a door gap for each door this room has (the gap is a door tile, solid until the door is open)
    for (y = 0; y < GH; y++) for (x = 0; x < GW; x++) if (x === 0 || y === 0 || x === GW - 1 || y === GH - 1) tiles[y][x] = '#';
    R.doorTiles = {};
    for (d in R.doors) {
      var dt = this.doorTiles(d);
      R.doorTiles[d] = dt;
      for (i = 0; i < 2; i++) tiles[dt[i][1]][dt[i][0]] = 'D';
      // a clear lane in front of each door so a template can never block it
      for (i = 1; i <= 4; i++) for (var j = 0; j < 2; j++) {
        var lx = d === 'n' || d === 's' ? dt[j][0] : (d === 'w' ? i : GW - 1 - i), ly = d === 'w' || d === 'e' ? dt[j][1] : (d === 'n' ? i : GH - 1 - i);
        if (tiles[ly][lx] === '#' || tiles[ly][lx] === 'x' || tiles[ly][lx] === 'S' || tiles[ly][lx] === 'B') tiles[ly][lx] = '.';
      }
    }
    // flood fill from the first used door: anything not reachable becomes wall, so nothing is sealed in or spawned in a pocket
    var seedCell = null;
    for (d in R.doors) { var e0 = this.entryPoint(d); seedCell = [Math.floor(e0.x / T), Math.floor(e0.y / T)]; break; }
    if (!seedCell) seedCell = [GW / 2, GH / 2];
    var seen = [], stack = [seedCell];
    for (y = 0; y < GH; y++) seen.push(new Array(GW).fill(false));
    while (stack.length) {
      var c = stack.pop(), cx = c[0], cy = c[1];
      if (cx < 0 || cy < 0 || cx >= GW || cy >= GH || seen[cy][cx]) continue;
      if (tiles[cy][cx] === '#') continue;
      seen[cy][cx] = true;
      stack.push([cx + 1, cy], [cx - 1, cy], [cx, cy + 1], [cx, cy - 1]);
    }
    var spawns = [], bossAt = null;
    for (y = 0; y < GH; y++) for (x = 0; x < GW; x++) {
      var ch = tiles[y][x];
      if (ch !== '#' && ch !== 'D' && !seen[y][x]) { tiles[y][x] = '#'; continue; }
      if (ch === 'S') { spawns.push({ x: (x + 0.5) * T, y: (y + 0.5) * T }); tiles[y][x] = '.'; }
      else if (ch === 'B') { bossAt = { x: (x + 0.5) * T, y: (y + 0.5) * T }; tiles[y][x] = '.'; }
    }
    R.tiles = tiles;
    R.spikes = [];
    for (y = 0; y < GH; y++) for (x = 0; x < GW; x++) if (tiles[y][x] === 'x') R.spikes.push({ x: x * T, y: y * T, w: T, h: T });
    R.bossAt = bossAt || { x: Forge.VW / 2, y: Forge.VH * 0.36 };
    R.spawnPoints = spawns;
    this.fillRoom(F, R, rng);
  },

  // ---------------------------------------------------------------- enemies for a room
  // The enemy kinds a floor uses: def.enemies = ['chaser', ...] or [{ kind, weight, cost, from }]
  floorPool: function (def, first) {
    var list = def.enemies || [], pool = [], enemies = Forge.content.enemies;
    for (var i = 0; i < list.length; i++) {
      var it = typeof list[i] === 'string' ? { kind: list[i] } : list[i];
      if (!enemies[it.kind]) { Forge.warnings.push('floor "' + def.name + '" uses unknown enemy kind "' + it.kind + '"'); continue; }
      var ed = Forge.enemyDef(it.kind);
      if (first && (ed.first === false || ed.behavior === 'charger' || ed.behavior === 'turret')) continue;     // the first room is for learning
      pool.push({ kind: it.kind, weight: num(it.weight, 1), cost: num(it.cost, num(ed.cost, 1)) });
    }
    if (!pool.length && first) return this.floorPool(def, false).filter(function (p) { return Forge.enemyDef(p.kind).hp <= 4; });
    return pool;
  },

  fillRoom: function (F, R, rng) {
    var def = F.def, T = Forge.TILE, i, k;
    R.waves = []; R.wave = -1;
    if (R.kind === 'start' || R.kind === 'reward') {
      R.cleared = true;
      if (R.kind === 'reward') {      // a free heart and some gold, and a pedestal that gives one upgrade
        R.pickups.push({ kind: 'heart', x: 430, y: 270, value: 2 }, { kind: 'upgrade', x: 480, y: 270, value: 1 }, { kind: 'gold', x: 530, y: 270, value: 6 });
      }
      return;
    }
    if (R.kind === 'boss') { R.waves = []; return; }          // the boss is spawned by Actors when the room starts
    var first = R.kind === 'first', pool = this.floorPool(def, first);
    if (!pool.length) { Forge.warnings.push('floor "' + def.name + '" has no enemies: its rooms will be empty'); R.cleared = true; return; }
    var nWaves = first ? 1 : Math.max(1, Math.floor(num(def.waves, 1)));
    var budget = def.budget || [3, 5];
    var lo = num(budget[0], 3), hi = num(budget[1], lo);
    var firstCap = Math.max(1, Math.floor(num(Forge.cfg('firstRoomEnemies', 3), 3)));
    // enemies get more numerous with the floor and with how far the room is from the start
    var depth = (R.id / Math.max(1, F.rooms.length - 1));
    for (var w = 0; w < nWaves; w++) {
      var bodies = 0, total = first ? firstCap : Math.round(rng.range(lo, hi) * (0.85 + 0.3 * depth) / (nWaves > 1 ? 1.35 : 1)), spent = 0, wave = [], tries = 0;
      var avoid = first ? [{ x: Forge.VW / 2, y: Forge.VH / 2 }] : [];      // the player starts the run in the middle of the first room
      var pts = R.spawnPoints.filter(function (s) { return !first || Math.hypot(s.x - 480, s.y - 270) >= 190; }), reach = this.reachable(R);
      while (spent < total && tries++ < 40) {
        var it = pool[this.weighted(pool, rng)];
        if (first && bodies >= firstCap) break;
        if (spent + it.cost > total + 0.01 && wave.length) break;
        var p = pts.length && rng() < 0.85 ? pts.splice(rng.int(0, pts.length - 1), 1)[0] : this.randomSpot(R, reach, rng, wave.concat(avoid), first);
        if (!p) break;
        wave.push({ kind: it.kind, x: p.x, y: p.y });
        spent += it.cost;
        bodies += first && Forge.enemyDef(it.kind).behavior === 'swarm' ? Math.min(3, Math.floor(num(Forge.enemyDef(it.kind).group, 4))) : 1;      // a swarm is several bodies
      }
      if (!wave.length) { var q = this.randomSpot(R, reach, rng, avoid, first); if (q) wave.push({ kind: pool[0].kind, x: q.x, y: q.y }); }
      R.waves.push(wave);
    }
  },
  weighted: function (pool, rng) {
    var sum = 0, i; for (i = 0; i < pool.length; i++) sum += pool[i].weight;
    var r = rng() * sum;
    for (i = 0; i < pool.length; i++) { r -= pool[i].weight; if (r <= 0) return i; }
    return pool.length - 1;
  },
  reachable: function (R) {
    var out = [], T = Forge.TILE;
    for (var y = 2; y < Forge.GH - 2; y++) for (var x = 2; x < Forge.GW - 2; x++) if (R.tiles[y][x] === '.') out.push({ x: (x + 0.5) * T, y: (y + 0.5) * T });
    return out;
  },
  // a floor spot far from every door (so a player coming in is never ambushed) and from the enemies already placed
  randomSpot: function (R, spots, rng, placed, first) {
    var best = null, bestScore = -1;
    for (var n = 0; n < 24 && spots.length; n++) {
      var s = spots[rng.int(0, spots.length - 1)], ok = true, score = 1e9, d;
      for (d in R.doors) { var e = this.entryPoint(d); score = Math.min(score, Math.hypot(s.x - e.x, s.y - e.y)); }
      for (var i = 0; i < placed.length; i++) score = Math.min(score, Math.hypot(s.x - placed[i].x, s.y - placed[i].y) * 1.4);
      if (score < (first ? 180 : 130)) ok = false;
      if (ok && score > bestScore) { best = s; bestScore = score; }
    }
    return best;
  },

  // ---------------------------------------------------------------- collision
  tileAt: function (R, gx, gy) {
    if (gx < 0 || gy < 0 || gx >= Forge.GW || gy >= Forge.GH) return '#';
    return R.tiles[gy][gx];
  },
  // is this tile blocking right now? (a door tile blocks while its door is closed)
  blocked: function (R, gx, gy) {
    var c = this.tileAt(R, gx, gy);
    if (c === '#') return true;
    if (c === 'D') { var d = this.doorOfTile(R, gx, gy); return !(d && d.open); }
    return false;
  },
  doorOfTile: function (R, gx, gy) {
    for (var k in R.doorTiles) for (var i = 0; i < 2; i++) if (R.doorTiles[k][i][0] === gx && R.doorTiles[k][i][1] === gy) return R.doors[k];
    return null;
  },
  // does a box (centre x, y; size w, h) overlap a blocking tile?
  hitsWall: function (R, x, y, w, h) {
    var T = Forge.TILE, x0 = Math.floor((x - w / 2) / T), x1 = Math.floor((x + w / 2 - 0.001) / T);
    var y0 = Math.floor((y - h / 2) / T), y1 = Math.floor((y + h / 2 - 0.001) / T);
    for (var gy = y0; gy <= y1; gy++) for (var gx = x0; gx <= x1; gx++) if (this.blocked(R, gx, gy)) return true;
    return false;
  },
  pointBlocked: function (R, x, y) { var T = Forge.TILE; return this.blocked(R, Math.floor(x / T), Math.floor(y / T)); },
  // move an entity (centre x, y; w, h) by dx, dy, one axis at a time; returns which axes were blocked
  move: function (R, e, dx, dy) {
    var hit = { x: false, y: false }, steps = Math.max(1, Math.ceil(Math.max(Math.abs(dx), Math.abs(dy)) / 8)), i;
    var sx = dx / steps, sy = dy / steps;
    for (i = 0; i < steps; i++) {
      if (sx) { if (this.hitsWall(R, e.x + sx, e.y, e.w, e.h)) { hit.x = true; sx = 0; } else e.x += sx; }
      if (sy) { if (this.hitsWall(R, e.x, e.y + sy, e.w, e.h)) { hit.y = true; sy = 0; } else e.y += sy; }
    }
    return hit;
  },
  // push an entity out of a wall it ended up in (a spawn, a teleport, a door closing on it)
  unstick: function (R, e) {
    if (!this.hitsWall(R, e.x, e.y, e.w, e.h)) return;
    for (var r = 4; r < 200; r += 4) for (var a = 0; a < 6.283; a += 0.5) {
      var nx = e.x + Math.cos(a) * r, ny = e.y + Math.sin(a) * r;
      if (nx > 40 && ny > 40 && nx < Forge.VW - 40 && ny < Forge.VH - 40 && !this.hitsWall(R, nx, ny, e.w, e.h)) { e.x = nx; e.y = ny; return; }
    }
    e.x = Forge.VW / 2; e.y = Forge.VH / 2;
  }
};

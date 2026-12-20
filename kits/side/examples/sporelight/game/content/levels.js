/* SPORELIGHT levels: the original chunk generator (unchanged), run once at load, then written out as
   plain level data: a tile grid plus pixel lists. The enemies and the boss are data too. */
"use strict";

var LEVEL_H = 640;              // 16 tiles tall
var GROUND_Y = 480;             // default ground surface

var SLEVELS = [
  { name: 'GREENLIT HOLLOW', sub: 'Chapter I - The last light sinks',
    theme: 0, seed: 1337, chunks: 9, diff: 0, music: 'cave',
    intro: 'The Great Mycelium is failing. Its light drains into the Rot below.\nYou are Wick - the last spark kindled from the final spore.\nDescend. Rekindle the heart.' },
  { name: 'DRIPSTONE DEEPS', sub: 'Chapter II - Water remembers',
    theme: 1, seed: 24601, chunks: 11, diff: 1, music: 'deep',
    intro: 'Cold water carries the glow away, drop by drop.\nThe deeps are quiet - too quiet.' },
  { name: 'THE ROTGARDEN', sub: 'Chapter III - Things that grew wrong',
    theme: 2, seed: 90210, chunks: 12, diff: 2, music: 'rot',
    intro: 'Here the Rot has learned to grow.\nEvery bulb is a mouth. Every mouth is waiting.' },
  { name: 'BLACKSPORE ABYSS', sub: 'Chapter IV - Where light goes to die',
    theme: 3, seed: 66613, chunks: 13, diff: 3, music: 'deep',
    intro: 'Your flame is the only thing this place has ever seen.\nIt will have to be enough.' },
  { name: 'HEART OF THE MYCELOTH', sub: 'Final - The Rot made flesh',
    theme: 4, seed: 5150, chunks: 0, diff: 4, music: 'boss', boss: true,
    intro: 'The Myceloth waits at the bottom of the world.\nIt has been eating the light for a very long time.' }
];

// ---------------------------------------------------------------- generation
var SGen = {
  level: null,

  build: function (index) {
    var cfg = SLEVELS[index];
    var th = THEMES[cfg.theme];
    var rng = makeRNG(cfg.seed);
    var L = {
      index: index, cfg: cfg, name: cfg.name, sub: cfg.sub, intro: cfg.intro,
      theme: th, seed: cfg.seed, boss: !!cfg.boss,
      cols: [], plats: [], movers: [], hazards: [], enemies: [],
      glimmers: [], buds: [], checkpoints: [], solids: [],
      spawn: { x: 120, y: GROUND_Y - 60 }, exit: null,
      w: 0, h: LEVEL_H, decor: []
    };
    if (cfg.boss) this._buildBossArena(L, rng);
    else this._generate(L, rng, cfg);
    return L;
  },

  _generate: function (L, rng, cfg) {
    var nChunks = cfg.chunks;
    var COLS_PER = 16;
    var total = 8 + nChunks * COLS_PER + 10;      // lead-in + chunks + lead-out
    L.cols = new Array(total);
    for (var i = 0; i < total; i++) L.cols[i] = GROUND_Y;

    var cursor = 8;                 // safe lead-in (flat, no enemies)
    var diff = cfg.diff;

    // difficulty ramps inside a level too
    for (var c = 0; c < nChunks; c++) {
      var d = clamp(diff + Math.floor(c / Math.max(1, nChunks / 3)), 0, 3);
      var kind = this._pickChunk(rng, c, nChunks, d);
      cursor = this['_chunk_' + kind](L, rng, cursor, d, c);
    }
    // lead-out: flat run to the portal
    for (i = cursor; i < total; i++) L.cols[i] = GROUND_Y;
    L.exit = { x: (total - 6) * TILE, y: GROUND_Y - 30, open: true };
    L.w = total * TILE;
  },

  _pickChunk: function (rng, c, n, d) {
    if (c === 0) return 'flat';                       // gentle start
    if (c === n - 1) return 'arena';                  // closing fight
    var pool;
    if (d === 0) pool = ['flat', 'gap', 'steps', 'pillars', 'spikes', 'flat', 'gap'];
    else if (d === 1) pool = ['flat', 'gap', 'steps', 'pillars', 'spikes', 'ceiling', 'mover', 'ledge', 'arena'];
    else if (d === 2) pool = ['gap', 'steps', 'pillars', 'spikes', 'ceiling', 'mover', 'ledge', 'arena', 'pit', 'gap'];
    else pool = ['gap', 'pit', 'pillars', 'spikes', 'ceiling', 'mover', 'ledge', 'arena', 'steps', 'pit'];
    return rng.pick(pool);
  },

  // each chunk returns the next free column index
  _chunk_flat: function (L, rng, c, d, idx) {
    var w = 16;
    var top = GROUND_Y;
    for (var i = 0; i < w; i++) L.cols[c + i] = top;
    // gentle undulation
    if (rng.chance(0.6)) {
      var up = rng.int(1, 2) * TILE;
      for (i = 4; i < 12; i++) L.cols[c + i] = top - up;
    }
    this._spawnEnemyChunk(L, rng, c, w, d, 0.55);
    this._scatterGlimmers(L, rng, c, w, top);
    if (rng.chance(0.35)) this._addCheckpoint(L, c + 8);
    return c + w;
  },

  _chunk_gap: function (L, rng, c, d, idx) {
    var w = 16, gw = d >= 2 ? 4 : 3;
    var gs = c + 5 + rng.int(0, 2);
    for (var i = 0; i < w; i++) L.cols[c + i] = GROUND_Y;
    for (i = 0; i < gw; i++) L.cols[gs + i] = -1;
    // platform bridging wide gaps
    if (gw >= 4) {
      L.plats.push({ x: (gs + 1) * TILE, y: GROUND_Y - 90, w: TILE * 2, h: 18, kind: 'float' });
    }
    this._spawnEnemyChunk(L, rng, c, w, d, 0.5, gs);
    // glimmer arc over the gap
    for (i = 0; i < 3; i++) {
      L.glimmers.push({ x: (gs + 0.5 + i) * TILE, y: GROUND_Y - 90 - Math.sin(i / 2 * Math.PI) * 30, taken: false, seed: rng.range(0, 6) });
    }
    if (rng.chance(0.3)) this._addCheckpoint(L, c + 2);
    return c + w;
  },

  _chunk_pit: function (L, rng, c, d, idx) {
    var w = 16, gw = 5;
    var gs = c + 6;
    for (var i = 0; i < w; i++) L.cols[c + i] = GROUND_Y;
    for (i = 0; i < gw; i++) L.cols[gs + i] = -1;
    L.movers.push({ x: gs * TILE, y: GROUND_Y - 40, w: TILE * 2, h: 18, kind: 'mover',
      ax: 'x', from: gs * TILE, to: (gs + gw - 2) * TILE, speed: 70 + d * 12, phase: rng.range(0, 6.28), dx: 0, dy: 0 });
    for (i = 0; i < 2; i++) {
      L.plats.push({ x: (gs + 1 + i * 3) * TILE, y: GROUND_Y - 150, w: TILE * 2, h: 18, kind: 'float' });
    }
    this._spawnEnemyChunk(L, rng, c, w, d, 0.4, gs);
    return c + w;
  },

  _chunk_steps: function (L, rng, c, d, idx) {
    var w = 16;
    for (var i = 0; i < w; i++) L.cols[c + i] = GROUND_Y;
    var dir = rng.chance(0.5) ? -1 : 1;
    var h = GROUND_Y;
    for (i = 3; i < 13; i++) {
      if ((i - 3) % 3 === 0) h += dir * TILE;
      h = clamp(h, GROUND_Y - TILE * 4, GROUND_Y);
      L.cols[c + i] = h;
    }
    for (i = 13; i < w; i++) L.cols[c + i] = h;
    this._spawnEnemyChunk(L, rng, c, w, d, 0.7);
    this._scatterGlimmers(L, rng, c, w, h - TILE * 2);
    return c + w;
  },

  _chunk_pillars: function (L, rng, c, d, idx) {
    var w = 16;
    for (var i = 0; i < w; i++) L.cols[c + i] = GROUND_Y;
    var n = 3 + (d >= 2 ? 1 : 0);
    for (i = 0; i < n; i++) {
      var px = (c + 2 + i * 4) * TILE;
      var py = GROUND_Y - (80 + (i % 2) * 70 + rng.int(0, 1) * 30);
      L.plats.push({ x: px, y: py, w: TILE * 2.4, h: 18, kind: 'float' });
      if (rng.chance(0.7)) L.glimmers.push({ x: px + TILE * 1.2, y: py - 34, taken: false, seed: rng.range(0, 6) });
    }
    // a hazard patch on the floor between pillars
    if (rng.chance(0.5 + d * 0.15)) {
      var hx = (c + 4) * TILE;
      L.hazards.push({ x: hx, y: GROUND_Y - 14, w: TILE * 2, h: 14 });
    }
    this._spawnEnemyChunk(L, rng, c, w, d, 0.8);
    return c + w;
  },

  _chunk_spikes: function (L, rng, c, d, idx) {
    var w = 16;
    for (var i = 0; i < w; i++) L.cols[c + i] = GROUND_Y;
    var n = 2 + d;
    for (var k = 0; k < n; k++) {
      var hx = (c + 3 + k * 4) * TILE;
      L.hazards.push({ x: hx, y: GROUND_Y - 16, w: TILE * (1 + (k % 2)), h: 16 });
      if (k % 2 === 0) L.plats.push({ x: hx - TILE * 0.5, y: GROUND_Y - 110, w: TILE * 2, h: 18, kind: 'float' });
    }
    this._spawnEnemyChunk(L, rng, c, w, d, 0.6);
    return c + w;
  },

  _chunk_ceiling: function (L, rng, c, d, idx) {
    var w = 16;
    for (var i = 0; i < w; i++) L.cols[c + i] = GROUND_Y;
    var cs = c + 3, cw = 10;
    L.plats.push({ x: cs * TILE, y: GROUND_Y - 260, w: cw * TILE, h: 60, kind: 'ceil' });
    // hanging thorns
    for (i = 0; i < 3; i++) {
      var hx = (cs + 2 + i * 3) * TILE;
      L.hazards.push({ x: hx, y: GROUND_Y - 200, w: TILE, h: 16, hang: true });
    }
    this._spawnEnemyChunk(L, rng, c, w, d, 0.75, -1);
    return c + w;
  },

  _chunk_mover: function (L, rng, c, d, idx) {
    var w = 16, gw = 5;
    var gs = c + 6;
    for (var i = 0; i < w; i++) L.cols[c + i] = GROUND_Y;
    for (i = 0; i < gw; i++) L.cols[gs + i] = -1;
    var vert = rng.chance(0.4);
    if (vert) {
      L.movers.push({ x: (gs + 2) * TILE, y: GROUND_Y - 60, w: TILE * 2, h: 18, kind: 'mover',
        ax: 'y', from: GROUND_Y - 200, to: GROUND_Y - 40, speed: 60 + d * 10, phase: rng.range(0, 6.28), dx: 0, dy: 0 });
    } else {
      L.movers.push({ x: gs * TILE, y: GROUND_Y - 70, w: TILE * 2, h: 18, kind: 'mover',
        ax: 'x', from: gs * TILE, to: (gs + gw - 2) * TILE, speed: 80 + d * 14, phase: rng.range(0, 6.28), dx: 0, dy: 0 });
    }
    L.plats.push({ x: (gs + gw) * TILE - TILE, y: GROUND_Y - 150, w: TILE * 2, h: 18, kind: 'float' });
    this._spawnEnemyChunk(L, rng, c, w, d, 0.5, gs);
    return c + w;
  },

  _chunk_ledge: function (L, rng, c, d, idx) {
    var w = 16;
    for (var i = 0; i < w; i++) L.cols[c + i] = GROUND_Y;
    var up = TILE * (2 + rng.int(0, 1));
    for (i = 3; i < 11; i++) L.cols[c + i] = GROUND_Y - up;
    // ramp up: step blocks
    L.plats.push({ x: (c + 1) * TILE, y: GROUND_Y - up * 0.5, w: TILE * 2, h: 18, kind: 'float' });
    L.plats.push({ x: (c + 11) * TILE, y: GROUND_Y - up * 0.5, w: TILE * 2, h: 18, kind: 'float' });
    if (d >= 2) L.hazards.push({ x: (c + 5) * TILE, y: GROUND_Y - up - 16, w: TILE * 2, h: 16 });
    this._spawnEnemyChunk(L, rng, c, w, d, 0.65);
    this._scatterGlimmers(L, rng, c, w, GROUND_Y - up - 40);
    return c + w;
  },

  _chunk_arena: function (L, rng, c, d, idx) {
    var w = 16;
    for (var i = 0; i < w; i++) L.cols[c + i] = GROUND_Y;
    // side ledges for vertical play
    L.plats.push({ x: (c + 1) * TILE, y: GROUND_Y - 130, w: TILE * 3, h: 18, kind: 'float' });
    L.plats.push({ x: (c + 12) * TILE, y: GROUND_Y - 130, w: TILE * 3, h: 18, kind: 'float' });
    if (d >= 1) L.plats.push({ x: (c + 6.5) * TILE, y: GROUND_Y - 210, w: TILE * 3, h: 18, kind: 'float' });
    this._spawnEnemyChunk(L, rng, c, w, d, 1.0, -1, true);
    if (rng.chance(0.5)) L.buds.push({ x: (c + 8) * TILE, y: GROUND_Y - 40, taken: false });
    this._addCheckpoint(L, c + 1);
    return c + w;
  },

  // ---------------------------------------------------------------- placement helpers
  _addCheckpoint: function (L, col) {
    var x = col * TILE + TILE * 0.5;
    var y = L.cols[Math.min(col, L.cols.length - 1)] === -1 ? GROUND_Y : L.cols[Math.min(col, L.cols.length - 1)];
    L.checkpoints.push({ x: x, y: y, active: false, col: col });
  },

  _scatterGlimmers: function (L, rng, c, w, top) {
    var n = rng.int(2, 4);
    for (var i = 0; i < n; i++) {
      var col = c + rng.int(1, w - 1);
      if (L.cols[col] === -1) continue;
      L.glimmers.push({ x: col * TILE + TILE * 0.5, y: L.cols[col] - 40 - rng.int(0, 2) * 40, taken: false, seed: rng.range(0, 6) });
    }
  },

  _enemyAllowed: function (d, rng) {
    var pool;
    if (d <= 0) pool = ['gnasher', 'gnasher', 'sporeling'];
    else if (d === 1) pool = ['gnasher', 'gnasher', 'drifter', 'spitter', 'sporeling'];
    else if (d === 2) pool = ['gnasher', 'drifter', 'spitter', 'husk', 'sporeling', 'gnasher'];
    else pool = ['husk', 'drifter', 'spitter', 'gnasher', 'sporeling', 'husk', 'drifter'];
    return rng.pick(pool);
  },

  _spawnEnemyChunk: function (L, rng, c, w, d, density, skipFrom, arena) {
    var n = Math.round((arena ? 2.2 : 1.5) * density * (1 + d * 0.35));
    if (d === 0 && !arena) n = Math.min(n, 1);
    var tries = 0;
    for (var i = 0; i < n && tries < 24; i++) {
      tries++;
      var col = c + rng.int(2, w - 2);
      if (col >= L.cols.length) continue;
      if (skipFrom >= 0 && col >= skipFrom - 1 && col <= skipFrom + 5) continue;
      if (L.cols[col] === -1) continue;
      var type = this._enemyAllowed(d, rng);
      var y = L.cols[col];
      if (type === 'drifter') y = y - 150 - rng.int(0, 2) * 40;
      if (type === 'husk') y = y;
      L.enemies.push({ type: type, x: col * TILE, y: y, col: col, home: col * TILE });
    }
  },

  // ---------------------------------------------------------------- boss arena
  _buildBossArena: function (L, rng) {
    var total = 46;                        // 1840 px
    L.cols = new Array(total);
    for (var i = 0; i < total; i++) L.cols[i] = GROUND_Y;
    // side walls
    L.plats.push({ x: -40, y: 0, w: 40, h: LEVEL_H, kind: 'wall' });
    L.plats.push({ x: total * TILE, y: 0, w: 40, h: LEVEL_H, kind: 'wall' });
    // dodging ledges
    L.plats.push({ x: 6 * TILE, y: GROUND_Y - 150, w: TILE * 3, h: 18, kind: 'float' });
    L.plats.push({ x: (total - 9) * TILE, y: GROUND_Y - 150, w: TILE * 3, h: 18, kind: 'float' });
    L.plats.push({ x: 15 * TILE, y: GROUND_Y - 250, w: TILE * 3, h: 18, kind: 'float' });
    L.plats.push({ x: (total - 18) * TILE, y: GROUND_Y - 250, w: TILE * 3, h: 18, kind: 'float' });
    L.spawn = { x: 180, y: GROUND_Y - 60 };
    L.w = total * TILE;
    L.bossSpawn = { x: (total - 16) * TILE, y: GROUND_Y };
    L.exit = { x: 300, y: GROUND_Y - 30, open: false };
    L.arenaMin = 4 * TILE; L.arenaMax = (total - 4) * TILE;
    for (i = 0; i < 5; i++) {
      L.glimmers.push({ x: (8 + i * 7) * TILE, y: GROUND_Y - 60, taken: false, seed: rng.range(0, 6) });
    }
    L.checkpoints.push({ x: 6 * TILE, y: GROUND_Y, active: false, col: 6 });
  }
};

// ---------------------------------------------------------------- convert generator output into kit level data
function sporeLevel(index) {
  var L = SGen.build(index), cfg = SLEVELS[index], T = TILE, ROWS = LEVEL_H / T, x, r, i;
  var grid = [];
  for (r = 0; r < ROWS; r++) {
    var row = '';
    for (x = 0; x < L.cols.length; x++) row += (L.cols[x] !== -1 && r * T >= L.cols[x]) ? '#' : '.';
    grid.push(row);
  }
  var size = { gnasher: 34, drifter: 26, spitter: 30, husk: 48, sporeling: 22 };
  var d = {
    name: cfg.name, sub: cfg.sub, intro: cfg.intro, theme: THEMES[cfg.theme], music: cfg.music, seed: cfg.seed, dark: THEMES[cfg.theme].dark,
    boss: !!cfg.boss, grid: grid, platforms: [], hazards: L.hazards, movers: [], pickups: [], checkpoints: [], spawns: [],
    playerStart: { x: L.spawn.x + 13, y: GROUND_Y }
  };
  for (i = 0; i < L.plats.length; i++) {
    var p = L.plats[i];
    if (p.kind === 'wall') continue;                         // the kit builds the edge walls itself
    d.platforms.push({ x: p.x, y: p.y, w: p.w, h: p.h, kind: p.kind, oneway: p.kind === 'float' });
  }
  for (i = 0; i < L.movers.length; i++) { var m = L.movers[i]; d.movers.push({ x: m.x, y: m.y, w: m.w, h: m.h, axis: m.ax, from: m.from, to: m.to, speed: m.speed, phase: m.phase }); }
  for (i = 0; i < L.glimmers.length; i++) d.pickups.push({ x: L.glimmers[i].x, y: L.glimmers[i].y, kind: 'coin', seed: L.glimmers[i].seed });
  for (i = 0; i < L.buds.length; i++) d.pickups.push({ x: L.buds[i].x, y: L.buds[i].y, kind: 'heal', seed: i });
  for (i = 0; i < L.checkpoints.length; i++) d.checkpoints.push({ x: L.checkpoints[i].x, y: L.checkpoints[i].y });
  for (i = 0; i < L.enemies.length; i++) d.spawns.push({ kind: L.enemies[i].type, x: L.enemies[i].x + size[L.enemies[i].type] / 2, y: L.enemies[i].y });
  if (cfg.boss) {
    d.exit = { x: L.exit.x, y: L.exit.y + 30, open: false };
    d.bossSpawn = { x: L.bossSpawn.x, y: L.bossSpawn.y };
    d.arena = [L.arenaMin / T, L.arenaMax / T];
  } else d.exit = { x: L.exit.x, y: L.exit.y + 30, open: true };
  return d;
}

Forge.content.levels = [0, 1, 2, 3, 4].map(sporeLevel);

// ---------------------------------------------------------------- enemies (data)
Forge.content.enemies = {
  gnasher:   { behavior: 'charger', w: 34, h: 26, hp: 2, speed: 58, dmg: 1, score: 25, kb: 190, sight: 300, sightY: 70, windS: 0.42, chargeSpeed: 250, chargeS: 0.6, recoverS: 0.45 },
  drifter:   { behavior: 'flyer',   w: 26, h: 30, hp: 1, speed: 74, dmg: 1, score: 20, kb: 150, sense: 240, sight: 5000 },
  spitter:   { behavior: 'shooter', w: 30, h: 48, hp: 3, speed: 0, dmg: 0, score: 30, kb: 120, chargeS: 1.15, range: 440, rangeY: 240,
               muzzle: { x: 10, y: 12 }, shot: { speed: 285, g: 120, life: 3.2, dmg: 1, size: 6 } },
  husk:      { behavior: 'charger', w: 48, h: 60, hp: 6, speed: 40, dmg: 1, score: 60, kb: 90, kbMul: 0.4, sight: 330, sightY: 80, windS: 0.8, windSfx: 'roar',
               chargeSpeed: 320, chargeS: 1.15, stunS: 1.35 },
  sporeling: { behavior: 'hopper',  w: 22, h: 22, hp: 1, speed: 0, dmg: 1, score: 15, kb: 130, hopS: [0.7, 1.2], hopVy: 400, hopVx: 130, sight: 5000,
               explode: { fuse: 0.3, trigger: 70, blast: 80, hurt: 62, dmg: 2 } }
};

// ---------------------------------------------------------------- the boss: THE MYCELOTH (data + a little animation code)
Forge.content.boss = {
  name: 'THE MYCELOTH', w: 160, h: 210, hp: 64, score: 2000, wakeRange: 760, introS: 2.6, phaseS: 1.5, bob: 3,
  hurt: [ { x: 54, y: 106, w: 52, h: 52, mult: 2, label: 'CORE HIT' }, { x: 18, y: 60, w: 124, h: 150, mult: 1 } ],
  contact: { x: 24, y: 34, w: 112, h: 176 },
  phases: [
    { below: 1.01, cool: [1.2, 1.9],   attacks: ['slam', 'spew', 'slam', 'summon'] },
    { below: 0.66, cool: [0.92, 1.44], attacks: ['slam', 'spew', 'tendril', 'summon', 'slam'] },
    { below: 0.33, cool: [0.68, 1.06], attacks: ['charge', 'slam', 'spew', 'tendril', 'charge', 'summon'] }
  ],
  attacks: {
    slam: { dur: 1.7, sfx: 'roar', exposed: [0.75, 1.7],
      events: [
        { at: 0.55, do: 'wave', dir: 'both', ox: 60, speed: 340, speedPerPhase: 30, sfx: 'thud', shake: 18, stop: 0.09, flash: 0.22 },
        { at: 0.55, do: 'debris', n: 6, nPerPhase: 3 }
      ] },
    spew: { dur: 1.88, durPerPhase: 0.34, exposed: [1.9, 99],
      events: [ { at: 0, do: 'shoot', count: 3, spread: 0.28, speed: 300, vyBias: -60, g: 210, life: 3.4, oy: 46, aimY: 40, repeat: { n: 2, nPerPhase: 1, every: 0.34 } } ] },
    summon: { dur: 1.5, events: [ { at: 0.5, do: 'summon', kinds: { 1: ['gnasher', 'sporeling'], 2: ['gnasher', 'sporeling', 'drifter'] }, nByPhase: [2, 2, 3], spread: 320, flyHeight: 170, sfx: 'roar' } ] },
    tendril: { dur: 2.2, events: [ { at: 0.4, do: 'pillar', n: 3, nPerPhase: 1, spread: 260, stagger: 0.16, sfx: 'roar' } ] },
    charge: { dur: 2.0, sfx: 'roar', faceUntil: 0.6, move: { from: 0.6, to: 2.0, speed: 430, speedPerPhase: 60, shake: 3, stunEnd: true } }
  },
  init: function (b) {
    b.armL = { cx: -34, cy: 26, ex: -46, ey: 66 }; b.armR = { cx: 34, cy: 26, ex: 46, ey: 66 };
    b.eyeOpen = 0; b.lookX = 0; b.headTilt = 0; b.inflate = 0; b.roar = 0;
  },
  animate: function (b, dt, env) {
    var p = Forge.Actors.player, bcx = b.x + b.w / 2, pcx = p.x + p.w / 2, t = b.t, s = b.state;
    b.lookX = clamp((pcx - bcx) / 260, -1, 1);
    function arms(tilt) {
      var k = clamp(dt * 9, 0, 1);
      var tl = { cx: -34 - tilt * 10, cy: 26 - tilt * 60, ex: -46 - tilt * 16, ey: 66 - tilt * 118 };
      var tr = { cx: 34 + tilt * 10, cy: 26 - tilt * 60, ex: 46 + tilt * 16, ey: 66 - tilt * 118 };
      for (var f in tl) { b.armL[f] = lerp(b.armL[f], tl[f], k); b.armR[f] = lerp(b.armR[f], tr[f], k); }
    }
    if (s === 'sleep') { b.eyeOpen = 0; arms(0.2); }
    else if (s === 'intro') { b.eyeOpen = clamp(t / 1.6, 0, 1); b.headTilt = Math.sin(t * 2) * 0.03; }
    else if (s === 'phase') { b.eyeOpen = 1; b.inflate = Math.sin(t * 12) * 0.5 + 0.5; }
    else if (s === 'idle') { b.eyeOpen = lerp(b.eyeOpen, 0.75 + Math.sin(b.anim * 2) * 0.1, dt * 4); b.headTilt = lerp(b.headTilt, 0, dt * 3); b.inflate = 0; arms(0); }
    else if (s === 'slam') { if (t < 0.55) { var k = t / 0.55; arms(-1 - k * 1.2); b.inflate = k * 0.5; } else if (t < 0.75) arms(1.4); else { arms(0.2); b.inflate = 0; } }
    else if (s === 'spew') { b.eyeOpen = 1; b.inflate = 0.3 + Math.sin(t * 14) * 0.2; arms(-0.4); }
    else if (s === 'summon') { b.eyeOpen = 1; b.inflate = 0.6; arms(-0.8); }
    else if (s === 'tendril') { b.eyeOpen = 1; arms(-1.0); }
    else if (s === 'charge') { b.eyeOpen = 1; if (t < 0.6) { b.inflate = 0.4; arms(0.9); } else b.headTilt = b.face * 0.16; }
    else if (s === 'stunned') { b.eyeOpen = 0.35 + Math.sin(b.anim * 12) * 0.15; b.headTilt = lerp(b.headTilt, 0.2, dt * 3); arms(0.3); }
    else if (s === 'die') { b.eyeOpen = Math.max(0, b.eyeOpen - dt); }
  }
};

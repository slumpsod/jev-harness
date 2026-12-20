/* ============================================================
   FORGE top-down kit - art_base.js
   The kit draws NO art of its own: every game draws its own floor, hero, enemies, boss, pickups, doors and HUD icons in
   content/art.js. What is here is (1) drawing helpers any game may use (Forge.draw) and (2) a stand-in for a piece a
   game forgot: a magenta box saying what is missing, and an entry in window.__game.errors the first time it is drawn,
   so a checker (and the studio's player bot) reports "art.player is missing" instead of a game shipping a placeholder.
   A game must draw: backdrop (or tile), spikes, door, portal, zone, player, bolt, bullet, enemies.<kind> for each enemy
   kind, boss, pickup, heart, coinIcon, upgradeIcon (or upgradeIcons.<id> for every upgrade). Optional: titleHero, prepare(room).
   Every function is (ctx, thing, env). env = { t, room, theme, pal(name), cfg }. Things are drawn around their centre.
   ============================================================ */
"use strict";

Forge.draw = {
  disc: function (ctx, x, y, r, col) { ctx.fillStyle = col; ctx.beginPath(); ctx.arc(x, y, Math.max(0.5, r), 0, 6.2832); ctx.fill(); },
  roundRect: function (ctx, x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y); ctx.lineTo(x + w - r, y); ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r); ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    ctx.lineTo(x + r, y + h); ctx.quadraticCurveTo(x, y + h, x, y + h - r);
    ctx.lineTo(x, y + r); ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  },
  // two eyes looking along `face` (an angle) from the centre x, y
  eyes: function (ctx, x, y, face, gap, r) {
    var cx = Math.cos(face), cy = Math.sin(face), px = -cy, py = cx;
    for (var s = -1; s <= 1; s += 2) {
      var ex = x + cx * gap * 0.6 + px * gap * s, ey = y + cy * gap * 0.6 + py * gap * s;
      Forge.draw.disc(ctx, ex, ey, r, '#ffffff'); Forge.draw.disc(ctx, ex + cx * r * 0.45, ey + cy * r * 0.45, r * 0.5, '#10141c');
    }
  },
  // a thin line along an enemy's aim that fills as it winds up (frac 0..1)
  telegraph: function (ctx, e, frac, len, col) {
    ctx.save(); ctx.globalAlpha = 0.25 + 0.5 * frac; ctx.strokeStyle = col; ctx.lineWidth = 2 + 3 * frac;
    ctx.beginPath(); ctx.moveTo(e.x, e.y); ctx.lineTo(e.x + Math.cos(e.face) * len, e.y + Math.sin(e.face) * len); ctx.stroke(); ctx.restore();
  }
};

Forge.ART_SLOTS = ['spikes', 'door', 'portal', 'zone', 'player', 'bolt', 'bullet', 'boss', 'pickup', 'heart', 'coinIcon', 'upgradeIcon'];
Forge.ART_OPTIONAL = ['prepare', 'titleHero', 'upgradeIcons'];

// The stand-in for a missing piece: reported once, drawn loud.
Forge.missingArt = function (name) {
  var told = false;
  return function (ctx, thing) {
    if (!told) { told = true; Forge.err('art.' + name + ' is missing: the kit has no default art, draw it in content/art.js'); }
    var x = 0, y = 0, w = 28, h = 28, T = Forge.TILE, a = arguments;
    if (name === 'backdrop') { ctx.fillStyle = '#300030'; ctx.fillRect(0, 0, VW, VH); x = 40; y = 40; w = 360; h = 40; }
    else if (name === 'heart' || name === 'coinIcon') { x = a[1] - 14; y = a[2] - 14; }
    else if (name === 'upgradeIcon' || name === 'upgradeIcons') { x = a[2] - 30; y = a[3] - 30; w = 60; h = 60; }
    else if (name === 'door' && thing && thing.tiles) { x = thing.tiles[0][0] * T; y = thing.tiles[0][1] * T; w = (thing.tiles[1][0] - thing.tiles[0][0] + 1) * T; h = (thing.tiles[1][1] - thing.tiles[0][1] + 1) * T; }
    else if (name === 'spikes' && thing) { x = thing.x; y = thing.y; w = num(thing.w, 30); h = num(thing.h, 30); }
    else if (thing && typeof thing === 'object' && isFinite(thing.x)) {
      w = thing.r ? thing.r * 2 : num(thing.w, 28); h = thing.r ? thing.r * 2 : num(thing.h, 28);
      if (thing.size) { w = h = thing.size * 2; }
      x = thing.x - w / 2; y = thing.y - h / 2;
    }
    ctx.save();
    ctx.fillStyle = '#ff00ff'; ctx.fillRect(x, y, w, h);
    ctx.fillStyle = '#000000'; ctx.font = 'bold 11px monospace'; ctx.fillText('ART: ' + name, x + 2, y + 12);
    ctx.restore();
  };
};

// The art the game uses: its own content/art.js, with a stand-in (and an error) for anything it left out.
// The floor needs `backdrop` (the whole room, every frame) or `tile` (one tile, cached when the room starts).
Forge.buildArt = function () {
  var c = Forge.content.art || {}, a = {}, k, i;
  for (i = 0; i < Forge.ART_SLOTS.length; i++) a[Forge.ART_SLOTS[i]] = Forge.missingArt(Forge.ART_SLOTS[i]);
  if (!c.backdrop && !c.tile) a.backdrop = Forge.missingArt('backdrop');
  for (k in c) if (k !== 'enemies') a[k] = c[k];
  a.enemies = {};
  for (k in (c.enemies || {})) a.enemies[k] = c.enemies[k];
  var missing = {};
  a.enemyDraw = function (ctx, e, env) {
    var fn = a.enemies[e.kind] || a.enemies[e.behavior];
    if (!fn) fn = missing[e.kind] || (missing[e.kind] = Forge.missingArt('enemies.' + e.kind));
    fn(ctx, e, env);
  };
  Forge.art = a;
  return a;
};

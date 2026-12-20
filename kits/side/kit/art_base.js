/* ============================================================
   FORGE side kit - art_base.js
   The kit draws NO art of its own: every game draws its own world, hero, enemies, boss, pickups and HUD icons in
   content/art.js. What is here is (1) drawing helpers any game may use (Forge.draw) and (2) a stand-in for a piece a
   game forgot: a magenta box saying what is missing, and an entry in window.__game.errors the first time it is drawn,
   so a checker (and the studio's player bot) reports "art.player is missing" instead of a game shipping a placeholder.
   A game must draw (whatever it shows): backdrop, solid, hazard, player, enemies.<kind> for each enemy kind, boss,
   pickup, checkpoint, exit, projectile, wave, pillar, debris, heart, coinIcon. Optional: prepare(level), titleHero.
   Every function is (ctx, thing, env). env = { t, level, theme, cam, pal(name) }.
   ============================================================ */
"use strict";

Forge.draw = {
  roundRect: function (ctx, x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y); ctx.lineTo(x + w - r, y); ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r); ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    ctx.lineTo(x + r, y + h); ctx.quadraticCurveTo(x, y + h, x, y + h - r);
    ctx.lineTo(x, y + r); ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  },
  eyes: function (ctx, x, y, gap, r, look) {
    ctx.fillStyle = '#ffffff';
    ctx.beginPath(); ctx.arc(x - gap, y, r, 0, 6.2832); ctx.arc(x + gap, y, r, 0, 6.2832); ctx.fill();
    ctx.fillStyle = '#10141c';
    ctx.beginPath(); ctx.arc(x - gap + look, y, r * 0.5, 0, 6.2832); ctx.arc(x + gap + look, y, r * 0.5, 0, 6.2832); ctx.fill();
  }
};

Forge.ART_SLOTS = ['backdrop', 'solid', 'hazard', 'player', 'boss', 'pickup', 'checkpoint', 'exit', 'projectile', 'wave',
                   'pillar', 'debris', 'heart', 'coinIcon'];
Forge.ART_OPTIONAL = ['prepare', 'titleHero'];

// The stand-in for a missing piece: reported once, drawn loud.
Forge.missingArt = function (name) {
  var told = false;
  return function (ctx, thing) {
    if (!told) { told = true; Forge.err('art.' + name + ' is missing: the kit has no default art, draw it in content/art.js'); }
    var x = 0, y = 0, w = 32, h = 32;
    if (name === 'backdrop') { ctx.fillStyle = '#300030'; ctx.fillRect(0, 0, VW, VH); x = 40; y = 40; w = 360; h = 40; }
    else if (thing && typeof thing === 'object' && isFinite(thing.x)) { x = thing.x; y = thing.y; w = num(thing.w, 32); h = num(thing.h, 32); }
    else if (typeof thing === 'number') { x = thing; y = arguments[2]; w = 16; h = 16; }
    ctx.save();
    ctx.fillStyle = '#ff00ff'; ctx.fillRect(x, y, w, h);
    ctx.fillStyle = '#000000'; ctx.font = 'bold 11px monospace'; ctx.fillText('ART: ' + name, x + 2, y + 12);
    ctx.restore();
  };
};

// The art the game uses: its own content/art.js, with a stand-in (and an error) for anything it left out.
Forge.buildArt = function () {
  var c = Forge.content.art || {}, a = {}, k, i;
  for (i = 0; i < Forge.ART_SLOTS.length; i++) a[Forge.ART_SLOTS[i]] = Forge.missingArt(Forge.ART_SLOTS[i]);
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

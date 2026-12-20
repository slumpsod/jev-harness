/* YOUR GAME'S ART. The kit draws nothing itself: until a piece is drawn here, the game shows a magenta box saying
   "ART: <name>" in its place and window.__game.errors lists it (the checker fails the game while any is missing).
   Draw every piece below in this game's own style, in code. Each is (ctx, thing, env); env = { t, room, theme, pal(name), cfg }.
   Things are drawn around their centre x, y (world pixels). Read kit/README.md "art.js" for more. Forge.draw has disc(),
   roundRect(), eyes(ctx,x,y,face,gap,r) and telegraph(ctx,e,frac,len,col).

   backdrop(ctx, room, env)    OR  tile(ctx, kind, x, y, s, env, room): the floor. `tile` is one 30px tile ('floor' or 'wall', x y =
                               top-left), drawn once per room; `backdrop` is the whole 960x540 room, every frame (room.tiles = rows)
   spikes(ctx, r, env)         a spike tile: r = {x,y,w,h} (top-left)
   door(ctx, d, env)           a door: d = {dir ('n','s','e','w'), tiles [[gx,gy],[gx,gy]], open, locked}; tile = 30px
   portal(ctx, p, env)         the exit portal: p = {x,y,r,t}
   zone(ctx, z, env)           a boss blast warning: z = {x,y,r,t,delay,blown} (skip it when z.t < 0)
   player(ctx, p, env)         the hero: p = {x,y,w,h, aim (angle), vx,vy, hurtT, shootT, dashT, dashX, dashY, animT}
   enemies: { <kind>: fn }     one per enemy kind in enemies.js: e = {x,y,w,h, face (angle), state ('spawn','idle','aim','wind','charge',
                               'stun'), stateT, hurtT, t, def, hp, maxHp}
   boss(ctx, b, env)           b = {x,y,w,h, face, phase, state, hittable, hurtT, t, stateT, dead, color}
   bolt(ctx, b, env)           the hero's shot: b = {x,y, ang, size}
   bullet(ctx, b, env)         an enemy or boss shot: b = {x,y, r, col}
   pickup(ctx, k, env)         k = {x,y, kind ('gold' | 'heart' | 'upgrade'), t, seed}   ('upgrade' is the pedestal in a reward room)
   heart(ctx, x, y, on, low, env)   one HUD heart (on = full, low = the last one)
   coinIcon(ctx, x, y, env)    the HUD coin
   upgradeIcon(ctx, up, x, y, env)  a card picture: up = {id, name, color}; or give upgradeIcons: { <id>: fn } for single upgrades
   titleHero(ctx, env)         optional: a picture on the title screen (default: the player, big)
   prepare(room)               optional: build caches when a room starts
*/
"use strict";
Forge.content.art = {
  enemies: {}
};

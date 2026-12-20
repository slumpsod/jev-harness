/* YOUR GAME'S ART. The kit draws nothing itself: until a piece is drawn here, the game shows a magenta box saying
   "ART: <name>" in its place and window.__game.errors lists it (the checker fails the game while any is missing).
   Draw every piece below in this game's own style, in code. Each is (ctx, thing, env); env = { t, level, theme, cam,
   pal(name) }. Read kit/README.md "Art" for what each thing holds. Forge.draw has roundRect(ctx,x,y,w,h,r) and eyes().

   backdrop(ctx, level, env)   the sky and parallax layers behind everything (fill the whole 960x540 view)
   solid(ctx, r, env)          ground, walls and platforms: r = {x,y,w,h, kind, oneWay}
   hazard(ctx, r, env)         spikes and the like: r = {x,y,w,h}
   player(ctx, p, env)         the hero: p = {x,y,w,h, face, sx,sy (squash), vx, onGround, runPhase, attackT, hurtT, invuln, dead}
   enemies: { <kind>: fn }     one per enemy kind in levels.js: e = {x,y,w,h, kind, behavior, dir, anim, hurtT, hp, def, chargeT}
   boss(ctx, b, env)           b = {x,y,w,h, face, state, phase, hurtT, exposed, hp, maxHp}
   pickup(ctx, pk, env)        pk = {x,y, kind ('coin' | 'heal'), seed}
   checkpoint(ctx, c, env)     c = {x,y, active}
   exit(ctx, ex, env)          ex = {x,y, open}
   projectile(ctx, b, env)     b = {x,y, size, vx,vy}
   wave(ctx, w, env)           the boss's ground wave: w = {x,y, dir, life, maxLife}
   pillar(ctx, td, env)        pillars from the floor: td = {x,y, phase ('tele' | ...), risen 0..1}
   debris(ctx, d, env)         falling rocks: d = {x,y, size, rot}
   heart(ctx, x, y, on, low, env)   one HUD heart (on = full, low = last one)
   coinIcon(ctx, x, y, env)    the HUD coin
   titleHero(ctx, env)         optional: a picture on the title screen
   prepare(level)              optional: build offscreen layers once per level
*/
"use strict";
Forge.content.art = {
  enemies: {}
};

/* STARTER (copied from Tiny Crypt): a placeholder game that runs at once. Replace this with your own enemies; it is data only.
   The art is NOT here: draw every piece in art.js. */
"use strict";
Forge.content.enemies = {
  skull:  { behavior: 'chaser', hp: 2, speed: 78, score: 10, color: '#e8e0d0' },
  bat:    { behavior: 'swarm', hp: 1, speed: 125, group: 3, score: 5, color: '#8a60c0' },
  archer: { behavior: 'shooter', hp: 2, speed: 60, score: 20, color: '#c08a50', shot: { speed: 200 } },
  ram:    { behavior: 'charger', hp: 4, speed: 58, score: 25, color: '#b04050', chargeSpeed: 400 },
  totem:  { behavior: 'turret', hp: 5, score: 30, color: '#6a8070', pattern: 'ring', count: 8, coolS: [2.2, 3.0] }
};

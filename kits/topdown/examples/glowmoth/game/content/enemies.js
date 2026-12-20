/* GLOWMOTH enemies: eight kinds on the kit's six behaviours. */
"use strict";
Forge.content.enemies = {
  mite:      { behavior: 'chaser', w: 22, h: 22, hp: 2, speed: 76, score: 10, color: '#c05a9a' },
  wisp:      { behavior: 'chaser', w: 16, h: 16, hp: 1, speed: 135, score: 12, color: '#7aeaff', first: false },
  sporeling: { behavior: 'swarm', hp: 1, speed: 120, group: 5, score: 4, color: '#e0ff8a' },
  puffcap:   { behavior: 'shooter', w: 28, h: 28, hp: 3, speed: 55, score: 22, color: '#d07ab0', near: 190, far: 320, chargeS: 0.8,
               shot: { speed: 190, count: 3, spread: 0.32, size: 6, color: '#ff6ac0' } },
  beetle:    { behavior: 'charger', w: 34, h: 30, hp: 6, speed: 55, score: 28, color: '#4a8a5a', windS: 0.7, chargeSpeed: 460, recoverS: 1.0, cost: 2.5 },
  thorn:     { behavior: 'turret', hp: 5, score: 25, color: '#3fae7a', pattern: 'aim', count: 2, spread: 0.22, coolS: [1.4, 2.0], chargeS: 0.5, shot: { speed: 230, size: 5 } },
  bloom:     { behavior: 'turret', w: 34, h: 34, hp: 7, score: 35, color: '#ff8ab0', pattern: 'spiral', rotate: 0.9, chargeS: 0.3, shot: { speed: 150, size: 6 }, cost: 3 },
  gloop:     { behavior: 'splitter', w: 40, h: 40, hp: 6, speed: 52, score: 30, color: '#8a60c0', split: { n: 3, kind: 'mite' }, cost: 2.5 }
};

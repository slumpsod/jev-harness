/* THE LAMPMOTHER: three phases. Each phase brings new attacks; below 66% she summons, below 33% she charges.
   Attacks are timelines of events the kit runs: shoot, ring (and spirals), slam, summon, and a dash. */
"use strict";
Forge.content.boss = {
  name: 'THE LAMPMOTHER', w: 110, h: 100, hp: 110, color: '#ffc860', score: 2500, speed: 50, keep: 190, introS: 1.3, phaseS: 1.3,
  phases: [
    { below: 1.01, cool: [1.2, 1.8], attacks: ['fan', 'flare', 'rain'] },
    { below: 0.66, cool: [1.0, 1.5], attacks: ['fan', 'spiral', 'rain', 'flare'], speed: 62, summon: { kinds: ['wisp', 'mite'], n: 2 } },
    { below: 0.33, cool: [0.8, 1.2], attacks: ['spiral', 'rush', 'rain', 'fan'], speed: 72, move: 'orbit', summon: { kinds: ['wisp'], n: 3 } }
  ],
  attacks: {
    fan:    { dur: 1.8, events: [{ at: 0.4, do: 'shoot', aim: 'player', count: 3, countPerPhase: 1, spread: 0.28, speed: 210, color: '#ff8a3a', repeat: { n: 2, every: 0.45 } }] },
    flare:  { dur: 2.0, sfx: 'telegraph', events: [{ at: 0.5, do: 'ring', count: 12, countPerPhase: 2, speed: 150, color: '#ffc860', repeat: { n: 1, every: 0.7 }, rot: 0.26 }] },
    rain:   { dur: 2.4, events: [{ at: 0.2, do: 'slam', target: 'random', n: 2, nPerPhase: 1, r: 62, delay: 0.9, stagger: 0.15, repeat: { n: 2, every: 0.7 } }] },
    spiral: { dur: 3.0, sfx: 'roar', events: [{ at: 0.4, do: 'ring', count: 3, speed: 170, rot: 0.34, color: '#ff6ac0', repeat: { n: 14, every: 0.16 } }] },
    rush:   { dur: 2.6, faceUntil: 0.9, move: { from: 0.9, to: 1.9, speed: 430 }, events: [{ at: 0.9, do: 'shake', shake: 5 }, { at: 1.95, do: 'ring', count: 14, speed: 200, color: '#ffc860', shake: 8 }] }
  }
};

/* TINY CRYPT boss: a simple abbot with one phase and two attacks. */
"use strict";
Forge.content.boss = {
  name: 'THE BONE ABBOT', w: 84, h: 84, hp: 36, color: '#d8d0b8', score: 800, speed: 45, keep: 170,
  introS: 1.2, phaseS: 1.2,
  phases: [{ below: 1.01, cool: [1.2, 1.9], attacks: ['fan', 'hymn'] }],
  attacks: {
    fan:  { dur: 1.7, events: [{ at: 0.4, do: 'shoot', aim: 'player', count: 3, spread: 0.3, speed: 200, repeat: { n: 2, every: 0.4 } }] },
    hymn: { dur: 2.0, sfx: 'telegraph', events: [{ at: 0.5, do: 'ring', count: 10, speed: 150, repeat: { n: 1, every: 0.6 }, rot: 0.3 }] }
  }
};

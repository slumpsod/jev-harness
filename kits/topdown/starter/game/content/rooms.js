/* STARTER (copied from Tiny Crypt): a placeholder game that runs at once. Replace this with your own rooms; it is data only.
   The art is NOT here: draw every piece in art.js.
   Grid characters: # wall, . floor, S enemy spawn point, B boss start, x spikes. The kit cuts the doors. */
"use strict";
Forge.content.rooms = [
  { name: 'crates', tags: ['combat', 'exit'], grid: [
    '################################',
    '#..............................#',
    '#..............................#',
    '#....##..................##....#',
    '#....##........S.........##....#',
    '#..............................#',
    '#.........####......####.......#',
    '#..S......#............#....S..#',
    '#..........................S...#',
    '#..........................S...#',
    '#..S......#............#....S..#',
    '#.........####......####.......#',
    '#..............................#',
    '#....##........S.........##....#',
    '#....##..................##....#',
    '#..............................#',
    '#..............................#',
    '################################'] }
];
Forge.content.floors = [
  { name: 'THE CELLAR', intro: 'Something is chewing in the dark.', rooms: 4, enemies: ['skull', 'bat', { kind: 'archer', weight: 0.6 }], budget: [3, 4],
    theme: { floor: '#2e2a3c', floorAlt: '#34304a' } },
  { name: 'THE CRYPT', intro: 'The abbot is awake.', rooms: 4, boss: true, enemies: ['skull', 'archer', 'ram', { kind: 'totem', weight: 0.5 }], budget: [3, 5],
    theme: { floor: '#262e34', floorAlt: '#2c363e', wall: '#566a78', wallTop: '#86a0b4' } }
];

/* STARTER (copied from Tiny Crypt): a placeholder game that runs at once. Replace this with your own upgrades; it is data only.
   The art is NOT here: draw every piece in art.js. */
"use strict";
Forge.content.upgrades = [
  { id: 'candle', name: 'SHARP CANDLE', desc: '+1 damage', effect: { damage: '+1' }, color: '#ffd24a' },
  { id: 'rosary', name: 'ROSARY', desc: 'shoot 30% faster', effect: { rate: '*1.3' }, color: '#9fffe0' },
  { id: 'relic', name: 'RELIC', desc: '+1 max health', effect: { maxHp: '+1' }, color: '#ff7aa8' },
  { id: 'boots', name: 'GRAVE BOOTS', desc: 'move 15% faster', effect: { speed: '*1.15' }, color: '#c6ff9f' }
];

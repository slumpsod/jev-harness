/* GLOWMOTH upgrades: ten gifts. `effect` changes stats (add, multiply or set); `apply(player, stats)` may do anything else. */
"use strict";
Forge.content.upgrades = [
  { id: 'spark', name: 'BRIGHTER SPARK', desc: '+1 damage', effect: { damage: '+1' }, color: '#fff2a8' },
  { id: 'flutter', name: 'FLUTTER', desc: 'shoot 25% faster', effect: { rate: '*1.25' }, color: '#b6ff6a' },
  { id: 'dust', name: 'WING DUST', desc: 'move 12% faster, dash recharges faster', effect: { speed: '*1.12', dashCd: '*0.8' }, color: '#7aeaff' },
  { id: 'cocoon', name: 'COCOON', desc: '+2 max health', effect: { maxHp: '+2' }, color: '#ff8ab0' },
  { id: 'lantern', name: 'LANTERN', desc: 'bolts fly farther and spores come to you', effect: { range: '*1.35', magnet: '+90' }, color: '#ffe27a' },
  { id: 'twin', name: 'TWIN FLAME', desc: 'one more bolt', rarity: 'rare', max: 2, effect: { shots: '+1', damage: '*0.85' }, color: '#ff8a3a' },
  { id: 'pierce', name: 'THREADLIGHT', desc: 'bolts pass through 1 enemy', rarity: 'rare', max: 3, effect: { pierce: '+1' }, color: '#c8a0ff' },
  { id: 'big', name: 'SUNDROP', desc: 'big slow bolts: +2 damage, shoot 20% slower', rarity: 'rare', effect: { damage: '+2', size: '*1.5', rate: '*0.8' }, color: '#ffc860' },
  { id: 'honey', name: 'HONEY', desc: 'heal 3 now', effect: { heal: 3 }, color: '#ffd24a' },
  { id: 'nectar', name: 'NECTAR', desc: '+1 max health and +1 damage, but you are slower', rarity: 'rare', effect: { maxHp: '+1', damage: '+1', speed: '*0.92' }, color: '#ff7aa8',
    apply: function (p, st) { Forge.FX.text(p.x, p.y - 30, 'SWEET', '#ffd24a', 18); } }
];

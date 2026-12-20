/* GLOWMOTH: a lamp-moth fights down through four glowing caves. Its own palette, music, texts and feel. */
"use strict";
Forge.content.config = {
  id: 'glowmoth',
  title: 'GLOWMOTH',
  subtitle: 'follow the light down',
  footer: 'four caves  -  one mother lamp',
  palette: {
    floor: '#10241f', floorAlt: '#12291f', wall: '#1d4a3a', wallTop: '#3fae7a', wallDark: '#07130f',
    accent: '#b6ff6a', accent2: '#ffe27a', text: '#d6f5e2', ink: '#f4fff0', title: ['#f4fff0', '#b6ff6a', '#3fae7a'],
    titleGlow: 'rgba(120,255,160,0.7)', player: '#ffe27a', enemy: '#c05a9a', boss: '#ffc860', coin: '#b6ff6a', heal: '#ff8ab0',
    bolt: '#fff2a8', enemyBolt: '#ff6ac0', door: '#b6ff6a', doorLocked: '#a03a5a', danger: '#ff6ac0', hazard: '#c05a9a',
    bossBar: ['#ff8a3a', '#ffc860', '#fff2a8'], panel: 'rgba(4,14,12,0.84)', bgTop: '#07130f', bgBot: '#10241f', textDim: 'rgba(160,220,190,0.55)'
  },
  feel: { moveSpeed: 230, attackMs: 220, boltSpeed: 660 },
  player: { maxHp: 6, damage: 1, w: 20, h: 20 },
  goldDropChance: 0.45, heartDropChance: 0.08, firstRoomEnemies: 3,
  rim: { on: true, color: '#fff2a8', blur: 10 },
  vignette: 0.55,
  defaultRooms: false,         // use only the templates in content/rooms.js, not the kit's eight
  music: {
    glow: { bpm: 92, root: 55, scale: [0, 2, 5, 7, 9], pad: 'sine', arp: [0, 2, 4, 3], drums: 0 },
    deep: { bpm: 104, root: 49, scale: [0, 3, 5, 7, 10], pad: 'triangle', arp: [0, 3, 1, 4], drums: 1 },
    lamp: { bpm: 140, root: 44, scale: [0, 1, 5, 7, 8], pad: 'sawtooth', arp: [0, 4, 2, 4], drums: 2 }
  },
  sfx: { shoot: function (A) { A.tone({ f: 900, f2: 1500, dur: 0.07, type: 'sine', gain: 0.06 }); } },
  text: { start: 'FLY DOWN', gameOver: 'THE LIGHT WENT OUT', gameOverSub: 'the caves are dark again', victory: 'THE LAMP IS YOURS', victorySub: 'every cave glows because of you',
          roomClear: 'BRIGHT', floorWord: 'CAVE', roomWord: 'CHAMBER', enemiesWord: 'DARK THINGS', upgradeTitle: 'TAKE A SPARK', upgradeSub: 'the cave is quiet. pick one gift' },
  howto: [['GOLD', 'spores: spend them on a reroll or a heart between caves']],
  howtoNotes: ['Doors open when the chamber is bright. Wisps are quick; beetles charge; puffcaps spit. Dash through bullets.']
};

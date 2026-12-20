/* STARTER: replace everything here with your game's own title, palette, feel and story (this is Tiny Tower's, as a working example). */
"use strict";
Forge.content.config = {
  id: 'tinydemo',
  title: 'UNTITLED',
  subtitle: 'a very small adventure',
  footer: 'three short levels  -  one slime king',
  palette: {
    bgTop: '#7ec8ff', bgBot: '#d8f0ff', ground: '#b0703c', groundLight: '#d89a58', groundDark: '#5a3418', crust: '#5cc46c',
    accent: '#ffffff', accent2: '#ffd24a', text: '#e8f0ff', ink: '#ffffff', title: ['#ffffff', '#ffe27a', '#ff9a4a'],
    titleGlow: 'rgba(255,200,90,0.8)', player: '#ff5a5a', enemy: '#c0507a', boss: '#6fd28f', coin: '#ffd24a', heal: '#ff7aa8',
    danger: '#ff6a6a', hazard: '#e0e0f0', bossBar: ['#6fd28f', '#a0e8a0', '#ffd24a'], panel: 'rgba(10,20,40,0.78)'
  },
  feel: { runSpeed: 250, jumpVel: 700 },
  player: { maxHp: 4 },
  abilities: { dash: false },
  coinDropChance: 0.2,
  vignette: 0.2,
  story: { title: 'UNTITLED', lines: ['The Slime King took the tower.', 'Climb three small levels.', 'Bonk him on the head.'] },
  text: { levelClear: 'NICE HOP!', bossClear: 'KING BONKED', gameOver: 'OOPS', victory: 'THE TOWER IS YOURS', victorySub: 'The slimes will remember this.', checkpointWord: 'FLAG' },
  howtoNotes: ['Bonk enemies with the attack key. Heads hurt the King most.']
};

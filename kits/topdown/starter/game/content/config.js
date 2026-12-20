/* STARTER: replace everything here with your game's own title, palette, feel and texts (this is Tiny Crypt's, as a working example). The art is NOT here: draw every piece in art.js. */
"use strict";
Forge.content.config = {
  id: 'untitled',
  title: 'UNTITLED',
  subtitle: 'a very small adventure',
  footer: 'two floors  -  one angry abbot',
  palette: {
    floor: '#2e2a3c', floorAlt: '#34304a', wall: '#5a5278', wallTop: '#8478b0', wallDark: '#1c1828',
    accent: '#9fffe0', accent2: '#ffd24a', text: '#e0e0f0', ink: '#ffffff', title: ['#ffffff', '#ffe27a', '#ff9a4a'],
    titleGlow: 'rgba(255,200,90,0.7)', player: '#5ad0ff', enemy: '#c0507a', boss: '#d8d0b8', coin: '#ffd24a', heal: '#ff7aa8',
    bolt: '#bff4ff', enemyBolt: '#ff7a8a', door: '#9fffe0', doorLocked: '#c04040', danger: '#ff6a6a', hazard: '#e0e0f0',
    bossBar: ['#d8d0b8', '#ffffff', '#ffd24a'], panel: 'rgba(14,10,28,0.82)', bgTop: '#1c1828', bgBot: '#2e2a3c'
  },
  feel: { moveSpeed: 220 },
  player: { maxHp: 5, damage: 1 },
  goldDropChance: 0.4,
  vignette: 0.45,
  text: { gameOver: 'YOU DIED', gameOverSub: 'the crypt keeps another', victory: 'CRYPT CLEARED', victorySub: 'The abbot rests. For now.', roomClear: 'CLEAR' },
  howtoNotes: ['Doors stay shut until the room is clear. Pick one upgrade between floors.']
};

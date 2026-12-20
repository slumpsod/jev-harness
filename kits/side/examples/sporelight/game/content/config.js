/* SPORELIGHT: title, palette, feel, music and story. */
"use strict";
Forge.content.config = {
  id: 'sporelight',
  title: 'SPORELIGHT',
  subtitle: 'D E P T H S   O F   T H E   G R E E N',
  footer: 'a cave-descent action platformer  -  made entirely in code',
  palette: {
    bgTop: '#04141a', bgBot: '#0a2b2c', ground: '#123134', groundLight: '#1d4a48', groundDark: '#071a1e', crust: '#3ddc97',
    accent: '#7dffd8', accent2: '#ffd9a0', text: '#a9c3cf', ink: '#fff6dd', title: ['#fffdf3', '#ffd9a0', '#ff9d5c'],
    titleGlow: 'rgba(255,170,90,0.75)', danger: '#ff8a9c', coin: '#ffe08a', heal: '#ff9fc4', hazard: '#3ddc97',
    bossBar: ['#ff3b6b', '#ff85b8', '#ffd166'], rim: '#ffd9a0'
  },
  player: { w: 26, h: 38, maxHp: 5 },
  vignette: 0.5, scanlines: 0.045, coinDropChance: 0.4,
  story: {
    title: 'SPORELIGHT',
    lines: ['The Great Mycelium is failing. Its light drains into the Rot below.',
            'You are Wick, the last spark kindled from the final spore.',
            'Descend. Rekindle the heart.'],
    seconds: 18
  },
  text: {
    start: 'BEGIN THE DESCENT', continue: 'CONTINUE', levelSelect: 'CHAPTER SELECT', levelWord: 'CHAPTER', levelsSub: 'the descent is yours to repeat',
    levelClear: 'CHAPTER COMPLETE', bossClear: 'THE ROT RELEASES ITS GRIP', gameOver: 'THE LIGHT GOES OUT',
    gameOverSub: 'but a spark remembers where it fell', victory: 'THE HEART BURNS AGAIN',
    victorySub: 'Wick carries the last spark up through the roots, and the green remembers.',
    clearLine: [['GLIMMERS', 'coins'], ['STRIKES', 'kills'], ['TIME', 'time']], checkpointWord: 'KINDLED', healWord: 'LIGHT',
    attackHelp: 'strike  -  hits the Myceloth core for double', howtoSub: 'keep the light alive'
  },
  victoryRows: [['GLIMMERS RECOVERED', 'coins'], ['ROT BANISHED', 'kills'], ['FLAME LOST', 'deaths'], ['TIME IN THE DARK', 'time'], ['SCORE', 'score']],
  howtoNotes: ['Glimmers are light you have not lost yet. Beacons kindle a new starting point.', 'Heartbuds mend your flame.'],
  thanks: 'THANK YOU FOR PLAYING SPORELIGHT',
  music: {
    title: { bpm: 82,  root: 55, scale: [0, 3, 5, 7, 10], pad: 'triangle', arp: [0, 2, 4, 2], drums: 0 },
    cave:  { bpm: 106, root: 49, scale: [0, 2, 3, 7, 8],  pad: 'sawtooth', arp: [0, 3, 2, 4], drums: 1 },
    deep:  { bpm: 114, root: 45, scale: [0, 1, 5, 7, 8],  pad: 'sawtooth', arp: [0, 4, 3, 2], drums: 1 },
    rot:   { bpm: 126, root: 43, scale: [0, 1, 4, 6, 7],  pad: 'square',   arp: [0, 2, 4, 3], drums: 2 },
    boss:  { bpm: 150, root: 41, scale: [0, 1, 5, 6, 8],  pad: 'sawtooth', arp: [0, 4, 2, 4], drums: 2 },
    win:   { bpm: 96,  root: 60, scale: [0, 4, 7, 11, 12], pad: 'triangle', arp: [0, 2, 4, 3], drums: 0 }
  }
};

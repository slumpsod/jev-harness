/* GLOWMOTH rooms and floors. Templates are built with a small helper here (a grid may be written out by hand or made by code).
   Characters: # wall  . floor  S spawn point  x spikes  B boss start. The kit cuts the doors and removes anything unreachable. */
"use strict";
(function () {
  var W = 32, H = 18;
  function grid(fn) {
    var rows = [], x, y;
    for (y = 0; y < H; y++) { var r = ''; for (x = 0; x < W; x++) r += fn(x, y) || '.'; rows.push(r); }
    return rows;
  }
  var spawn = function (list) { return function (x, y) { for (var i = 0; i < list.length; i++) if (list[i][0] === x && list[i][1] === y) return 'S'; }; };
  var both = function (a, b) { return function (x, y) { return a(x, y) || b(x, y); }; };

  Forge.content.rooms = [
    { name: 'glade', tags: ['start', 'combat', 'exit', 'reward'], grid: grid(both(function (x, y) {
        if ((x === 7 || x === 24) && (y === 5 || y === 12)) return '#'; if ((x === 8 || x === 25) && (y === 5 || y === 12)) return '#';
      }, spawn([[11, 3], [20, 3], [11, 14], [20, 14], [4, 8], [27, 9], [15, 8], [16, 9]]))) },
    { name: 'mushring', tags: ['combat', 'exit'], weight: 2, grid: grid(both(function (x, y) {
        var dx = (x - 15.5) / 5.5, dy = (y - 8.5) / 3.3, d = dx * dx + dy * dy;
        if (d < 1.15 && d > 0.55 && !((x === 15 || x === 16) && (y < 5 || y > 12)) && !((y === 8 || y === 9) && (x < 11 || x > 20))) return '#';
      }, spawn([[5, 3], [26, 3], [5, 14], [26, 14], [15, 8], [8, 8], [23, 9]]))) },
    { name: 'vines', tags: ['combat', 'exit'], grid: grid(both(function (x, y) {
        if ((y === 5 || y === 12) && x > 3 && x < 28 && !(x > 9 && x < 13) && !(x > 19 && x < 23)) return '#';
      }, spawn([[6, 3], [25, 3], [15, 8], [6, 14], [25, 14], [10, 8], [21, 9]]))) },
    { name: 'sinkholes', tags: ['combat', 'exit'], grid: grid(both(function (x, y) {
        if ((x > 8 && x < 12 && y > 4 && y < 8) || (x > 19 && x < 23 && y > 9 && y < 13)) return 'x';
        if ((x === 15 || x === 16) && (y === 3 || y === 14)) return '#';
      }, spawn([[5, 4], [26, 4], [5, 13], [26, 13], [15, 8], [15, 9], [12, 12], [19, 5]]))) },
    { name: 'hive', tags: ['combat', 'exit'], grid: grid(both(function (x, y) {
        var hx = x % 8, hy = y % 6;
        if (x > 5 && x < 26 && y > 3 && y < 14 && hx === 3 && hy === 2) return '#';
      }, spawn([[6, 3], [14, 3], [22, 3], [6, 14], [22, 14], [10, 8], [20, 9], [28, 8]]))) },
    { name: 'lamproom', tags: ['boss'], grid: grid(function (x, y) {
        if ((x === 7 || x === 24) && (y === 5 || y === 12)) return '#'; if ((x === 11 || x === 20) && (y === 8 || y === 9)) return '#';
        if (x === 15 && y === 5) return 'B';
      }) }
  ];

  Forge.content.floors = [
    { name: 'MEADOW GATE', intro: 'Soft light, soft things. Not for long.', rooms: 4, music: 'glow', enemies: ['mite', 'sporeling', { kind: 'puffcap', weight: 0.5 }, { kind: 'wisp', weight: 0.6 }],
      budget: [3, 5], theme: { floor: '#10241f', floorAlt: '#12291f', wall: '#1d4a3a', wallTop: '#3fae7a' } },
    { name: 'FUNGAL WARREN', intro: 'The spores are thick enough to taste.', rooms: 5, music: 'glow', waves: 1, dark: 0.35,
      enemies: ['mite', 'sporeling', 'puffcap', { kind: 'beetle', weight: 0.8 }, { kind: 'gloop', weight: 0.6 }, 'wisp'], budget: [4, 6],
      theme: { floor: '#161230', floorAlt: '#1b1638', wall: '#3a2a6a', wallTop: '#8a60c0', wallDark: '#0a0818', accent: '#c8a0ff' } },
    { name: 'THE HOLLOW CLOCK', intro: 'Something ticks. Something else waits.', rooms: 5, music: 'deep', waves: 2, dark: 0.5,
      enemies: ['mite', 'puffcap', 'beetle', 'thorn', { kind: 'bloom', weight: 0.5 }, 'gloop', 'wisp'], budget: [4, 6],
      theme: { floor: '#251a14', floorAlt: '#2a1d16', wall: '#6a4a2a', wallTop: '#e0a860', wallDark: '#120a06', accent: '#ffc860' } },
    { name: 'THE MOTHER LAMP', intro: 'She has been burning for a thousand years.', rooms: 4, boss: true, music: 'lamp', reward: false,
      enemies: ['mite', 'puffcap', 'beetle', 'thorn'], budget: [4, 5],
      theme: { floor: '#2a1210', floorAlt: '#31150f', wall: '#7a2a1a', wallTop: '#ff8a3a', wallDark: '#140604', accent: '#ffc860' } }
  ];
})();

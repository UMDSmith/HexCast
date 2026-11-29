/* Chips - top-bar dot (see docs/plugins.md). status = /chips/api/status, or null. */
(window.HexbarStatus = window.HexbarStatus || {})['chips'] = function (s) {
  if (!s) return { on: false, warn: false, title: 'Chips - not responding' };
  var n = +s.overlays || 0, c = +s.chips || 0;
  var what = !s.visible ? 'hidden' : c + ' chip' + (c === 1 ? '' : 's') + ' on screen';
  return { on: n > 0, warn: true,
           title: 'Chips — ' + what + ' · ' +
                  (n > 0 ? n + ' overlay' + (n === 1 ? '' : 's') + ' connected' : 'no overlay connected') };
};

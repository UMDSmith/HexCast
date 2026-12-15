/* Throw - top-bar dot (see docs/plugins.md). status = /throw/api/status, or null. */
(window.HexbarStatus = window.HexbarStatus || {})['throw'] = function (s) {
  if (!s) return { on: false, warn: false, title: 'Throw - not responding' };
  var n = +s.overlays || 0, v = s.vts || {};
  if (s.target === 'avatar') return { on: true, warn: false, title: 'Throw — at a Hexcast avatar (drawn on the avatar\'s own overlay)' };
  var who = s.target === 'vts' ? 'VTube Studio: ' + (v.state === 'connected' ? (v.model || 'connected') : (v.note || v.state)) : 'at a spot on screen';
  var ok = n > 0 && (s.target !== 'vts' || v.state === 'connected');
  return { on: ok, warn: true,
           title: 'Throw — ' + who + ' · ' + (n > 0 ? n + ' overlay' + (n === 1 ? '' : 's') + ' connected' : 'no overlay connected') };
};

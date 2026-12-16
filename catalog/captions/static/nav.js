/* Captions - top-bar dot (see docs/plugins.md). status = /captions/api/status, or null. */
(window.HexbarStatus = window.HexbarStatus || {})['captions'] = function (s) {
  if (!s) return { on: false, warn: false, title: 'Captions - not responding' };
  var n = +s.overlays || 0;
  return { on: n > 0, warn: true,
           title: 'Captions — ' + (n > 0 ? n + ' overlay' + (n === 1 ? '' : 's') + ' connected' : 'no overlay connected')
                  + (s.now ? ' · a prompt is up' : '') + (s.queue ? ' · ' + s.queue + ' in the queue' : '') };
};

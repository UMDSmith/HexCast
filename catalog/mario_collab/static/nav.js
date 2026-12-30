/* mar.io Collab - top-bar dot (see docs/plugins.md). status = /mario-collab/api/status, or null. */
(window.HexbarStatus = window.HexbarStatus || {})['mario_collab'] = function (s) {
  if (!s) return { on: false, warn: false, title: 'mar.io Collab - not responding' };
  var err = (s.ai && s.ai.error) || (s.human && s.human.error) || '';
  var n = (s.people || []).length;
  return { on: !!s.in_room && !err, warn: !!err,
           title: 'mar.io Collab - ' + (err ? err : s.in_room ? 'in room ' + s.room + ', ' + n + ' there' : 'not in a room') };
};

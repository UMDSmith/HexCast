/* Net Dive - top-bar dot. status = /net-dive/api/status, or null. */
(window.HexbarStatus = window.HexbarStatus || {})['net_dive'] = function (s) {
  if (!s) return { on: false, warn: false, title: 'Net Dive - not responding' };
  var t = 'Net Dive - ' + (s.active ? 'looking something up' : (s.enabled ? 'ready' : 'off')) + ' - ' + s.count + ' so far';
  if (!s.obs) t += ' - ' + s.obs_error;
  return { on: !!s.enabled, warn: !s.enabled, title: t };
};

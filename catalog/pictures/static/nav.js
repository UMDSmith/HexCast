/* Pictures - top-bar dot. status = /pictures/api/status, or null. */
(window.HexbarStatus = window.HexbarStatus || {})['pictures'] = function (s) {
  if (!s) return { on: false, warn: false, title: 'Pictures - not responding' };
  var t = 'Pictures - ' + (s.showing ? 'on stream: ' + s.showing : 'nothing on stream') + ' - ' + s.count + ' in the gallery';
  if (!s.obs) t += ' - ' + s.obs_error;
  return { on: true, warn: false, title: t };
};

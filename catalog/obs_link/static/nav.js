/* OBS Link - top-bar dot. status = /obs-link/api/status, or null. */
(window.HexbarStatus = window.HexbarStatus || {})['obs_link'] = function (s) {
  if (!s) return { on: false, warn: false, title: 'OBS Link - not responding' };
  if (s.connected) return { on: true, warn: false, title: 'OBS Link - connected' + (s.scene ? ' (' + s.scene + ')' : '') };
  return { on: false, warn: true, title: 'OBS Link - ' + (s.error || 'not connected') };
};

/* Every page with the top bar also gets obs.js: the Add to OBS button next to each OBS address, and the
   scene tabs for the plugins that keep a place per scene. */
(function () {
  if (window.HexObs || document.getElementById('hexobs-js')) return;
  var s = document.createElement('script');
  s.id = 'hexobs-js';
  s.src = '/plugins/obs_link/static/obs.js';
  document.head.appendChild(s);
})();

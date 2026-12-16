/* Live Now - top-bar dot. status = /live-now/api/status, or null. */
(window.HexbarStatus = window.HexbarStatus || {})['live_now'] = function (s) {
  if (!s) return { on: false, warn: false, title: 'Live Now - not responding' };
  var err = s.error || s.ticker_error;
  var n = (s.live || []).length;
  return { on: !err, warn: !!err,
           title: 'Live Now - ' + (err ? err : n + ' of ' + ((s.config || {}).channels || []).length + ' live') };
};

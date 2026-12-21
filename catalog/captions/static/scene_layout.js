/* Scene layout adapter: lets the OBS Link tab draw and move this plugin's pieces on a picture of a scene.
   It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  function q(s) { return encodeURIComponent(s); }
  var L = window.HexLayout = window.HexLayout || {};
  // Each part hangs from one point (its x, y); the box drawn is as wide and tall as the part can get. Which point of
  // the captions box that is comes from its settings (cap_anchor_x / cap_anchor_y).
  var AX = { left: 0, center: 0.5, right: 1 }, AY = { top: 0, middle: 0.5, bottom: 1 };
  var PARTS = [
    { id: "cap", label: "Captions",
      at: function (c) { return [c.cap_anchor_x in AX ? AX[c.cap_anchor_x] : 0.5, c.cap_anchor_y in AY ? AY[c.cap_anchor_y] : 1]; },
      size: function (c) { var pad = c.cap_pad_y != null ? c.cap_pad_y * 2 : c.cap_size * 0.56;
                           return [c.cap_width / 19.2, (c.cap_size * (c.cap_line || 1.28) * c.cap_lines + pad) / 10.8]; } },
    { id: "now", label: "What is playing", at: function () { return [0.5, 0]; }, size: function (c) { return [c.now_width / 19.2, (c.now_size * 1.25 * c.now_lines + c.now_size * 1.05) / 10.8]; } },
    { id: "q", label: "Queue counter", at: function () { return [0.5, 0.5]; }, size: function (c) { return [c.q_size * 6 / 19.2, c.q_size * 1.6 / 10.8]; } }
  ];
  var AT = {};        // the point each part hung from when it was last drawn: {scene + "|" + id: [ax, ay]}
  function part(id) { return PARTS.filter(function (p) { return p.id === id; })[0]; }
  function load(scene) {
    return get("/captions/api/config" + (scene ? "?scene=" + q(scene) : "")).then(function (d) { return { c: d.config, own: (scene && d.own) || {} }; });
  }
  L.captions = {
    tab: "/captions",
    overlays: [{ url: "/captions/overlay" }],
    load: function (scene) {
      return load(scene).then(function (d) {
        return { items: PARTS.map(function (p) {
          var s = p.size(d.c), a = AT[scene + "|" + p.id] = p.at(d.c);
          return { id: p.id, label: p.label, kind: "box", resize: false, w: s[0], h: s[1],
                   x: d.c[p.id + "_x"] - s[0] * a[0], y: d.c[p.id + "_y"] - s[1] * a[1], free: true,
                   own: Object.keys(d.own).some(function (k) { return k.indexOf(p.id + "_") === 0; }),
                   canHide: true, hidden: !d.c[p.id + "_on"] };
        }) };
      });
    },
    move: function (scene, id, b) {
      var p = part(id), body = {}, a = AT[scene + "|" + id] || p.at({});
      body[id + "_x"] = Math.max(0, Math.min(100, b.x + b.w * a[0])); body[id + "_y"] = Math.max(0, Math.min(100, b.y + b.h * a[1]));
      if (scene) body.scene = scene;
      return post("/captions/api/config", body);
    },
    hide: function (scene, id, on) { var body = {}; body[id + "_on"] = !on; if (scene) body.scene = scene; return post("/captions/api/config", body); },
    reset: function (scene) { return post("/captions/api/config", { scene: scene, reset: true }); }
  };
})();

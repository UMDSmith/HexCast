/* Scene layout adapter: lets the OBS Link tab draw and move this plugin's pieces on a picture of a scene.
   It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  function q(s) { return encodeURIComponent(s); }
  var L = window.HexLayout = window.HexLayout || {};
  // Each part hangs from one point (its x, y); the box drawn is as wide and tall as the part can get.
  var PARTS = [
    { id: "cap", label: "Captions", ax: 0.5, ay: 1, size: function (c) { return [c.cap_width / 19.2, (c.cap_size * 1.28 * c.cap_lines + c.cap_size * 0.56) / 10.8]; } },
    { id: "now", label: "What is playing", ax: 0.5, ay: 0, size: function (c) { return [c.now_width / 19.2, (c.now_size * 1.25 * c.now_lines + c.now_size * 1.05) / 10.8]; } },
    { id: "q", label: "Queue counter", ax: 0.5, ay: 0.5, size: function (c) { return [c.q_size * 6 / 19.2, c.q_size * 1.6 / 10.8]; } }
  ];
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
          var s = p.size(d.c);
          return { id: p.id, label: p.label, kind: "box", resize: false, w: s[0], h: s[1],
                   x: d.c[p.id + "_x"] - s[0] * p.ax, y: d.c[p.id + "_y"] - s[1] * p.ay, free: true,
                   own: Object.keys(d.own).some(function (k) { return k.indexOf(p.id + "_") === 0; }),
                   canHide: true, hidden: !d.c[p.id + "_on"] };
        }) };
      });
    },
    move: function (scene, id, b) {
      var p = part(id), body = {};
      body[id + "_x"] = Math.max(0, Math.min(100, b.x + b.w * p.ax)); body[id + "_y"] = Math.max(0, Math.min(100, b.y + b.h * p.ay));
      if (scene) body.scene = scene;
      return post("/captions/api/config", body);
    },
    hide: function (scene, id, on) { var body = {}; body[id + "_on"] = !on; if (scene) body.scene = scene; return post("/captions/api/config", body); },
    reset: function (scene) { return post("/captions/api/config", { scene: scene, reset: true }); }
  };
})();

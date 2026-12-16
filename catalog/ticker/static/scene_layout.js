/* Scene layout adapter: lets the OBS Link tab draw and move this plugin's pieces on a picture of a scene.
   It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  function q(s) { return encodeURIComponent(s); }
  var L = window.HexLayout = window.HexLayout || {};
  L.ticker = {
    tab: "/ticker",
    overlays: [{ url: "/ticker/overlay" }],
    load: function (scene) {
      return get("/ticker/api/tickers?scene=" + q(scene)).then(function (d) {
        var own = d.own || {};
        return { items: (d.tickers || []).map(function (t) {
          return { id: t.name, label: "Ticker " + t.name, kind: "box", x: t.box_x, y: t.box_y, w: t.box_w, h: t.box_h, angle: t.angle || 0,
                   own: !!own[t.name], canHide: true, hidden: !t.visible, max_w: 300 };
        }) };
      });
    },
    move: function (scene, id, b) {
      var body = { ticker: id, box_x: b.x, box_y: b.y, box_w: b.w, box_h: b.h }; if (scene) body.scene = scene;
      return post("/ticker/api/config", body);
    },
    hide: function (scene, id, on) { var body = { ticker: id, visible: !on }; if (scene) body.scene = scene; return post("/ticker/api/config", body); },
    reset: function (scene) {
      return get("/ticker/api/tickers?scene=" + q(scene)).then(function (d) {
        return Promise.all(Object.keys(d.own || {}).map(function (n) { return post("/ticker/api/config", { ticker: n, scene: scene, reset: true }); }));
      });
    }
  };
})();

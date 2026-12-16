/* Scene layout adapter: lets the OBS Link tab draw and move this plugin's pieces on a picture of a scene.
   It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  function q(s) { return encodeURIComponent(s); }
  var L = window.HexLayout = window.HexLayout || {};
  function list(scene) { return get("/chips/api/chips?scene=" + q(scene)); }
  L.chips = {
    tab: "/chips",
    overlays: [{ url: "/chips/overlay" }],
    load: function (scene) {
      return list(scene).then(function (d) {
        var own = d.own || {}, stacked = 0, items = [];
        (d.chips || []).forEach(function (c) {
          if (c.hidden && !c.scene_hidden) return;                    // switched off everywhere: nothing to place
          if (c.x == null || c.y == null) { stacked++; return; }
          items.push({ id: c.id, label: c.label || c.id, kind: "point", x: c.x, y: c.y, anchor: c.anchor,
                       own: !!(scene && own[c.id]), canHide: !!scene, hidden: !!c.scene_hidden });
        });
        return { items: items, note: stacked ? stacked + " chip" + (stacked > 1 ? "s have" : " has") + " no spot yet (stacked at the landing spot): place " + (stacked > 1 ? "them" : "it") + " on the Chips tab first" : "" };
      });
    },
    move: function (scene, id, b) {
      return list(scene).then(function (d) {
        var c = (d.chips || []).filter(function (x) { return x.id === id; })[0] || {};
        var body = { id: id, x: b.x, y: b.y, anchor: c.anchor || "top-left" }; if (scene) body.scene = scene;
        return post("/chips/api/place", body);
      });
    },
    hide: function (scene, id, on) { return post("/chips/api/place", on ? { id: id, scene: scene, hide: 1 } : { id: id, scene: scene }); },
    reset: function (scene) {
      return list(scene).then(function (d) {
        return Promise.all(Object.keys(d.own || {}).map(function (id) { return post("/chips/api/place", { id: id, scene: scene }); }));
      });
    }
  };
})();

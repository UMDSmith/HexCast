/* Scene layout adapter: lets the OBS Link tab draw and move this plugin's pieces on a picture of a scene.
   It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  function q(s) { return encodeURIComponent(s); }
  var L = window.HexLayout = window.HexLayout || {};
  L.countdown = {
    tab: "/countdown",
    overlays: [{ url: "/countdown/overlay" }],
    load: function (scene) {
      return get("/countdown/api/config").then(function (cfg) {
        var own = scene ? (cfg.scenes || {})[scene] : null, e = Object.assign({}, cfg, own || {});
        var items = [{ id: "timer", label: "Timer", kind: "box", x: e.box_x, y: e.box_y, w: e.box_w, h: e.box_h,
                       own: !!own, canHide: !!scene, hidden: !!(own && own.hidden) }];
        if (!e.bg_full && e.bg_style !== "none") items.push({ id: "bg", label: "Timer background", kind: "box",
          x: e.bg_box_x, y: e.bg_box_y, w: e.bg_box_w, h: e.bg_box_h, own: !!own, hidden: !!(own && own.hidden) });
        return { items: items };
      });
    },
    move: function (scene, id, b) {
      var p = id === "bg" ? "bg_box_" : "box_", body = {};
      body[p + "x"] = b.x; body[p + "y"] = b.y; body[p + "w"] = b.w; body[p + "h"] = b.h;
      if (scene) body.scene = scene;
      return post("/countdown/api/config", body);
    },
    hide: function (scene, id, on) { return post("/countdown/api/config", { scene: scene, hidden: !!on }); },
    reset: function (scene) { return post("/countdown/api/config", { scene: scene, reset: true }); }
  };
})();

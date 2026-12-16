/* Scene layout adapter: lets the OBS Link tab draw and move this plugin's pieces on a picture of a scene.
   It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  function q(s) { return encodeURIComponent(s); }
  var L = window.HexLayout = window.HexLayout || {};
  var API = "/pictures/api/config";
  function box(cfg, scene) { var p = cfg.placements || {}; return Object.assign({}, (scene && p[scene]) || p._default || {}); }
  function put(scene, change) {
    return get(API).then(function (cfg) {
      return post(API, { placement: { scene: scene || "_default", box: Object.assign(box(cfg, scene), change) } });
    });
  }
  L.pictures = {
    tab: "/pictures",
    overlays: [{ url: "/pictures/overlay" }],
    load: function (scene) {
      return get(API).then(function (cfg) {
        var b = box(cfg, scene);
        return { items: [{ id: "box", label: "Picture", kind: "box", x: b.x, y: b.y, w: b.w, h: b.h,
                           own: !!(scene && (cfg.placements || {})[scene]), canHide: true, hidden: !!b.hidden }] };
      });
    },
    move: function (scene, id, b) { return put(scene, { x: b.x, y: b.y, w: b.w, h: b.h }); },
    hide: function (scene, id, on) { return put(scene, { hidden: !!on }); },
    reset: function (scene) { return post(API, { placement: { scene: scene, box: null } }); }
  };
})();

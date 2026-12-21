/* Scene layout adapter: lets the OBS Link tab draw and move this plugin's pieces on a picture of a scene.
   It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  var L = window.HexLayout = window.HexLayout || {};
  var API = "/clips/api/config";
  L.clips = {
    tab: "/clips",
    overlays: [{ url: "/clips/overlay" }],
    load: function (scene) {
      return Promise.all([get(API), get("/clips/api/scenes")]).then(function (r) {
        var own = scene ? (r[1].scenes || {})[scene] : null, b = (own && own.box) || r[0].box || { x: 0, y: 0, w: 100, h: 100 };
        return { items: [{ id: "clip", label: "Clip", kind: "box", x: b.x, y: b.y, w: b.w, h: b.h,
                           own: !!own, canHide: !!scene, hidden: !!(own && own.hidden) }] };
      });
    },
    move: function (scene, id, b) {
      var box = { x: b.x, y: b.y, w: b.w, h: b.h };
      return post(API, scene ? { scene: scene, box: box } : { box: box });
    },
    hide: function (scene, id, on) { return post(API, { scene: scene, hidden: on ? true : null }); },
    reset: function (scene) { return post(API, { scene: scene, reset: true }); }
  };
})();

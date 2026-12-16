/* Scene layout adapter: lets the OBS Link tab draw and move this plugin's pieces on a picture of a scene.
   It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  function q(s) { return encodeURIComponent(s); }
  var L = window.HexLayout = window.HexLayout || {};
  L.giveaways = {
    tab: "/giveaways",
    overlays: [{ url: "/giveaways/overlay" }],
    load: function (scene) {
      return Promise.all([get("/giveaways/api/config"), get("/giveaways/api/scenes")]).then(function (r) {
        var own = scene ? (r[1].scenes || {})[scene] : null, e = Object.assign({}, r[0].look, own || {});
        return { items: [{ id: "card", label: "Giveaway card", kind: "preset", own: !!own, canHide: !!scene, hidden: !!e.hidden, fields: [
          { key: "position", label: "Where", value: e.position, options: [["center", "centre"], ["top", "top"], ["bottom", "bottom"], ["left", "left"], ["right", "right"]] },
          { key: "scale", label: "Size %", value: e.scale, type: "number", min: 40, max: 200, step: 5 }] }] };
      });
    },
    set: function (scene, id, key, value) {
      var body = {};
      if (scene) { body.scene = scene; body[key] = value; } else { body.look = {}; body.look[key] = value; }
      return post("/giveaways/api/config", body);
    },
    hide: function (scene, id, on) { return post("/giveaways/api/config", { scene: scene, hidden: on ? true : null }); },
    reset: function (scene) { return post("/giveaways/api/config", { scene: scene, reset: true }); }
  };
})();

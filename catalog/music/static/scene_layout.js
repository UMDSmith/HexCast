/* Scene layout adapter: lets the OBS Link tab draw and move this plugin's pieces on a picture of a scene.
   It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  function q(s) { return encodeURIComponent(s); }
  var L = window.HexLayout = window.HexLayout || {};
  L.music = {
    tab: "/ytm",
    overlays: [{ url: "/ytm/overlay" }],
    load: function (scene) {
      return Promise.all([get("/ytm/api/config"), get("/ytm/api/scenes")]).then(function (r) {
        var own = scene ? (r[1].scenes || {})[scene] : null, e = Object.assign({}, r[0].overlay, own || {});
        return { items: [{ id: "card", label: "Now playing card", kind: "preset", own: !!own, canHide: !!scene, hidden: !!e.hidden, fields: [
          { key: "align", label: "Side", value: e.align, options: [["left", "left"], ["center", "centre"], ["right", "right"]] },
          { key: "valign", label: "Height", value: e.valign, options: [["top", "top"], ["middle", "middle"], ["bottom", "bottom"]] },
          { key: "width", label: "Width px", value: e.width, type: "number", min: 200, max: 1600, step: 10 }] }] };
      });
    },
    set: function (scene, id, key, value) {
      var body = {};
      if (scene) { body.scene = scene; body[key] = value; } else { body.overlay = {}; body.overlay[key] = value; }
      return post("/ytm/api/config", body);
    },
    hide: function (scene, id, on) { return post("/ytm/api/config", { scene: scene, hidden: on ? true : null }); },
    reset: function (scene) { return post("/ytm/api/config", { scene: scene, reset: true }); }
  };
})();

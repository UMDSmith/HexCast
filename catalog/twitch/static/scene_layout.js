/* Scene layout adapter: lets the OBS Link tab draw and move this plugin's pieces on a picture of a scene.
   It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  function q(s) { return encodeURIComponent(s); }
  var L = window.HexLayout = window.HexLayout || {};
  var NAMES = { chat: "Chat", events: "Alerts" };
  function keys(id) { return id.slice(-3) === "-bg" ? ["bg_box_x", "bg_box_y", "bg_box_w", "bg_box_h"] : ["box_x", "box_y", "box_w", "box_h"]; }
  L.twitch = {
    tab: "/twitch",
    overlays: [{ url: "/twitch/chat" }, { url: "/twitch/events" }],
    load: function (scene) {
      return get("/twitch/api/config").then(function (cfg) {
        var items = [];
        ["chat", "events"].forEach(function (scope) {
          var own = scene ? ((cfg.scenes || {})[scene] || {})[scope] : null;
          var e = Object.assign({}, cfg[scope], own || {});
          var common = { overlay: "/twitch/" + scope, off: !e.box_enabled, own: !!own, canHide: !!scene, hidden: !!e.hidden,
                         note: e.box_enabled ? "" : "classic position, drag its box to place it" };
          items.push(Object.assign({ id: scope, label: NAMES[scope], kind: "box", x: e.box_x, y: e.box_y, w: e.box_w, h: e.box_h }, common));
          if (!e.bg_full) items.push(Object.assign({ id: scope + "-bg", label: NAMES[scope] + " background", kind: "box",
            x: e.bg_box_x, y: e.bg_box_y, w: e.bg_box_w, h: e.bg_box_h }, common, { canHide: false }));
        });
        return { items: items };
      });
    },
    move: function (scene, id, b) {
      var scope = id.split("-")[0], k = keys(id), part = { box_enabled: true }, body = {};
      part[k[0]] = b.x; part[k[1]] = b.y; part[k[2]] = b.w; part[k[3]] = b.h;
      body[scope] = part; if (scene) body.scene = scene;
      return post("/twitch/api/config", body);
    },
    hide: function (scene, id, on) { var body = { scene: scene }; body[id.split("-")[0]] = { hidden: !!on }; return post("/twitch/api/config", body); },
    reset: function (scene) { return post("/twitch/api/config", { scene: scene, reset: true }); }
  };
})();

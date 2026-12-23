/* Scene layout adapter: lets the layout editor and the OBS Link tab draw and move this plugin's pieces on a picture of
   a scene. It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  var L = window.HexLayout = window.HexLayout || {};
  var NAMES = { chat: "Chat", events: "Alerts" };
  var SIDES = [["left", "left (grow to the right)"], ["center", "middle"], ["right", "right (grow to the left)"]];
  // The chat's lines start 8 px inside its box. What is placed here is where the lines are, so an edge lined up
  // with another piece is lined up on stream too.
  var PX = 8 / 19.2, PY = 8 / 10.8;
  var SEEN = {};      // the settings as last loaded, per scene (the preview is drawn from them)
  function scopeOf(id) { return id.split("-")[0]; }
  function keys(id) { return id.slice(-3) === "-bg" ? ["bg_box_x", "bg_box_y", "bg_box_w", "bg_box_h"] : ["box_x", "box_y", "box_w", "box_h"]; }
  function settings(id, b) {         // a box on the picture -> the settings that put the piece there
    var k = keys(id), chat = id === "chat", out = { box_enabled: true };
    var x = Math.max(0, chat ? b.x - PX : b.x), y = Math.max(0, chat ? b.y - PY : b.y);
    out[k[0]] = x; out[k[1]] = y;
    out[k[2]] = Math.min(100 - x, chat ? b.x + b.w + PX - x : b.w); out[k[3]] = Math.min(100 - y, chat ? b.y + b.h + PY - y : b.h);
    return out;
  }
  function samples() {
    function m(n, name, color, text) { return { type: "chat", id: "ly" + n, ts: Date.now() / 1000, channel: "", channel_label: "", user: { name: name, color: color, badges: [] }, flags: {}, fragments: [{ t: "text", v: text }] }; }
    return [m(1, "HexFan42", "#ff7ac6", "This overlay looks amazing"), m(2, "ModMaria", "#2ecc71", "Remember to say hi to the new faces!"),
            m(3, "VIPVera", "#e005b9", "This one is a much longer message, so you can see how the words wrap inside the chat box when somebody writes a whole paragraph."),
            m(4, "newbie_nate", "#4ea1ff", "first time here, hi!")];
  }
  function send(win, msg) { msg.hexcast = "preview"; win.postMessage(msg, location.origin); }
  function shown(cfg) { return { chat: Object.assign({}, cfg.chat, { hidden: false }), events: Object.assign({}, cfg.events, { hidden: false }), alerts: cfg.alerts }; }
  function paint(wins, cfg) {
    var c = shown(cfg);
    if (wins[0]) send(wins[0], { type: "config", config: c });
    if (wins[1]) {
      send(wins[1], { type: "config", config: c });
      send(wins[1], { type: "event", still: true, event: { type: "event", kind: "follow", id: "ly", title: "New follower", body: "TestViewer just followed!", message: "", duration: 6 } });
    }
  }
  L.twitch = {
    tab: "/twitch",
    overlays: [{ url: "/twitch/chat" }, { url: "/twitch/events" }],
    load: function (scene) {
      return get("/twitch/api/config").then(function (cfg) {
        var items = [], eff = SEEN[scene] = { alerts: cfg.alerts };
        ["chat", "events"].forEach(function (scope) {
          var own = scene ? ((cfg.scenes || {})[scene] || {})[scope] : null;
          var e = eff[scope] = Object.assign({}, cfg[scope], own || {}), chat = scope === "chat", sideKey = chat ? "align" : "text_align";
          var common = { overlay: "/twitch/" + scope, off: !e.box_enabled, own: !!own, canHide: !!scene, hidden: !!e.hidden,
                         note: e.box_enabled ? "" : "classic position, drag its box to place it" };
          var picture = (e.bg_style === "image" || e.bg_style === "slice") && !!e.bg_image_url;     // as wide as its picture
          var dx = chat ? PX : 0, dy = chat ? PY : 0;
          items.push(Object.assign({ id: scope, label: NAMES[scope], kind: "box", x: e.box_x + dx, y: e.box_y + dy, w: e.box_w - 2 * dx, h: e.box_h - 2 * dy,
            text: (chat ? (e.bubble ? e.padding : 0) : e.bg_pad) / 19.2 || 0,
            fields: sideKey in e ? [{ key: sideKey, label: "Lines are at the", value: e[sideKey], options: SIDES }] : [] }, common));
          if (!e.bg_full) items.push(Object.assign({ id: scope + "-bg", label: NAMES[scope] + " background", kind: "box", tied: scope,
            x: e.bg_box_x, y: e.bg_box_y, w: e.bg_box_w, h: e.bg_box_h, resize: picture ? "y" : true }, common, { canHide: false }));
        });
        return { items: items };
      });
    },
    move: function (scene, id, b) {
      var body = {}; body[scopeOf(id)] = settings(id, b); if (scene) body.scene = scene;
      return post("/twitch/api/config", body);
    },
    set: function (scene, id, key, value) {              // (the side the lines are on is the same in every scene)
      var body = {}; body[scopeOf(id)] = {}; body[scopeOf(id)][key] = value;
      return post("/twitch/api/config", body);
    },
    hide: function (scene, id, on) { var body = { scene: scene }; body[scopeOf(id)] = { hidden: !!on }; return post("/twitch/api/config", body); },
    reset: function (scene) { return post("/twitch/api/config", { scene: scene, reset: true }); },
    // the layout editor's picture: the real overlays, with sample lines and an alert that stays up
    preview: function () { return ["/twitch/chat?preview=1", "/twitch/events?preview=1"]; },
    ready: function (wins, scene) {
      if (!SEEN[scene]) return;
      paint(wins, SEEN[scene]);
      if (wins[0]) { send(wins[0], { type: "clear" }); samples().forEach(function (m) { send(wins[0], { type: "chat", message: m }); }); }
    },
    sync: function (wins, scene) { if (SEEN[scene]) paint(wins, SEEN[scene]); },
    draw: function (wins, scene, id, b) {
      var c = SEEN[scene]; if (!c) return;
      Object.assign(c[scopeOf(id)], settings(id, b)); paint(wins, c);
    }
  };
})();

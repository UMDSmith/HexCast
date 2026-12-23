/* Scene layout adapter: lets the layout editor and the OBS Link tab draw and move this plugin's pieces on a picture of
   a scene. It uses only this plugin's own API. scene is "" for "All scenes" (the shared place).
   The shape is described in docs/obs_link.md ("For plugin authors"). */
(function () {
  function get(u) { return fetch(u, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function post(u, b) { return fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(function (r) { return r.json(); }); }
  function q(s) { return encodeURIComponent(s); }
  var L = window.HexLayout = window.HexLayout || {};
  // Each part hangs from one point (its x, y), and grows away from it; the box drawn is as wide and tall as the part
  // can get. Which point that is comes from its settings (*_anchor_x / *_anchor_y).
  var AX = { left: 0, center: 0.5, right: 1 }, AY = { top: 0, middle: 0.5, bottom: 1 };
  var GROW_X = [["left", "to the right"], ["center", "both ways"], ["right", "to the left"]];
  var GROW_Y = [["bottom", "upwards"], ["middle", "both ways"], ["top", "downwards"]];
  var PARTS = [
    { id: "cap", label: "Captions", ay: "bottom",
      size: function (c) { var pad = c.cap_pad_y != null ? c.cap_pad_y * 2 : c.cap_size * 0.56;
                           return [c.cap_width, c.cap_size * (c.cap_line || 1.28) * c.cap_lines + pad]; },
      text: function (c) { return c.cap_pad_x || 0; } },
    { id: "now", label: "What is playing", ay: "top",
      size: function (c) { return [c.now_width, c.now_size * 1.25 * c.now_lines + c.now_size * 1.05]; } },
    { id: "q", label: "Queue counter", ay: "middle", size: function (c) { return [c.q_size * 6, c.q_size * 1.6]; } }
  ];
  var AT = {};        // what each part was when it was last loaded: {scene + "|" + id: {ax, ay, w}}
  var VIEW = null;    // the preview page the layout editor shows, which knows the real size of each part
  function part(id) { return PARTS.filter(function (p) { return p.id === id; })[0]; }
  function load(scene) {
    return get("/captions/api/config" + (scene ? "?scene=" + q(scene) : "")).then(function (d) { return { c: d.config, own: (scene && d.own) || {} }; });
  }
  function anchor(c, p) { var x = c[p.id + "_anchor_x"], y = c[p.id + "_anchor_y"]; return [x in AX ? AX[x] : 0.5, AY[y in AY ? y : p.ay]]; }
  function size(c, p) {              // [w, h] in percent of the screen: measured when there is a preview, else worked out
    var s = p.size(c), m = null;
    try { m = VIEW && VIEW.CaptionsOverlay.box(p.id); } catch (e) {}
    if (m && m.h) s = [p.id === "q" ? m.w : s[0], m.h];
    return [s[0] / 19.2, s[1] / 10.8];
  }
  function clamp(v) { return Math.max(0, Math.min(100, v)); }
  function place(scene, id, b) {     // a box -> the settings that put the part there
    var a = AT[scene + "|" + id] || { ax: 0.5, ay: 0.5 }, body = {}, w = b.w;
    if (id !== "q" && a.w && Math.abs(b.w - a.w) > 0.02) { var px = Math.round(Math.max(200, Math.min(1900, b.w * 19.2))); body[id + "_width"] = px; w = px / 19.2; }
    body[id + "_x"] = clamp(b.x + w * a.ax); body[id + "_y"] = clamp(b.y + b.h * a.ay);
    return body;
  }
  L.captions = {
    tab: "/captions",
    overlays: [{ url: "/captions/overlay" }],
    load: function (scene) {
      return load(scene).then(function (d) {
        return { items: PARTS.map(function (p) {
          var c = d.c, s = size(c, p), a = anchor(c, p), fields = [];
          AT[scene + "|" + p.id] = { ax: a[0], ay: a[1], w: s[0] };
          if (p.id + "_anchor_x" in c) fields.push({ key: "anchor_x", label: "Grows", value: c[p.id + "_anchor_x"], options: GROW_X });
          if (p.id + "_anchor_y" in c) fields.push({ key: "anchor_y", label: "and", value: c[p.id + "_anchor_y"], options: GROW_Y });
          return { id: p.id, label: p.label, kind: "box", resize: p.id === "q" ? false : "x", w: s[0], h: s[1],
                   x: c[p.id + "_x"] - s[0] * a[0], y: c[p.id + "_y"] - s[1] * a[1], free: true, ax: a[0], ay: a[1],
                   min_w: 200 / 19.2, max_w: 1900 / 19.2, text: p.text ? p.text(c) / 19.2 : 0, fields: fields,
                   own: Object.keys(d.own).some(function (k) { return k.indexOf(p.id + "_") === 0; }),
                   canHide: true, hidden: !c[p.id + "_on"] };
        }) };
      });
    },
    move: function (scene, id, b) {
      var body = place(scene, id, b);
      if (scene) body.scene = scene;
      return post("/captions/api/config", body);
    },
    // which way a part grows: its spot goes to that side of the box, so the box itself stays where it is
    set: function (scene, id, key, value) {
      return load(scene).then(function (d) {
        var p = part(id), s = size(d.c, p), was = anchor(d.c, p), c = Object.assign({}, d.c), body = {};
        body[id + "_" + key] = c[id + "_" + key] = value;
        var is = anchor(c, p);
        body[id + "_x"] = clamp(d.c[id + "_x"] + s[0] * (is[0] - was[0])); body[id + "_y"] = clamp(d.c[id + "_y"] + s[1] * (is[1] - was[1]));
        if (scene) body.scene = scene;
        return post("/captions/api/config", body);
      });
    },
    hide: function (scene, id, on) { var body = {}; body[id + "_on"] = !on; if (scene) body.scene = scene; return post("/captions/api/config", body); },
    reset: function (scene) { return post("/captions/api/config", { scene: scene, reset: true }); },
    // the layout editor's picture: the real overlay with samples in it, and a part drawn at a place not saved yet
    preview: function (scene) { return ["/captions/overlay?preview=1&layout=1" + (scene ? "&scene=" + q(scene) : "")]; },
    ready: function (wins) { VIEW = wins[0] || null; },
    draw: function (wins, scene, id, b) { wins[0].postMessage({ type: "draft", values: place(scene, id, b) }, location.origin); }
  };
})();

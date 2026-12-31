/* Operator-installed procedural rigs. Each isolated document owns one avatar.
 * Only a single MessagePort crosses the boundary. One outstanding draw per rig
 * keeps a slow renderer from building up stale frames. */
(function () {
  'use strict';
  var HA = window.HexAvatar = window.HexAvatar || {};

  HA.loadProcedural = function (av, mid, spec, anchors) {
    var frame = document.createElement('iframe'), link = new MessageChannel(), port = link.port1;
    frame.setAttribute('sandbox', 'allow-scripts');
    frame.setAttribute('aria-hidden', 'true');
    frame.style.cssText = 'position:fixed;left:-100px;top:0;width:1px;height:1px;opacity:0;pointer-events:none;border:0';
    frame.tabIndex = -1;
    // The frame on screen: one picture, or - while items sit between the avatar's
    // layers - the pieces it was cut into, bottom up. The first is `sprite`.
    var pictures = [], asked = [];
    var preview = av.stage.role === 'preview', lastSent = -Infinity, queued = false;
    var sprite, timer, disposed = false, busy = false, sequence = 0, playing = null, values = {};
    var resolve, reject, clock = 0;
    var loaded = new Promise(function (yes, no) { resolve = yes; reject = no; });

    function addPicture() {
      var canvas = document.createElement('canvas');
      canvas.width = rig.width;
      canvas.height = rig.height;
      var receiver = canvas.getContext('bitmaprenderer');
      var ctx = receiver ? null : canvas.getContext('2d');
      var p = { sprite: new PIXI.Sprite(PIXI.Texture.from(canvas, true)) };
      p.sprite.anchor.set(0.5);
      p.show = function (bitmap) {
        if (receiver) receiver.transferFromImageBitmap(bitmap);
        else {
          ctx.clearRect(0, 0, canvas.width, canvas.height);
          ctx.drawImage(bitmap, 0, 0);
          bitmap.close();
        }
        p.sprite.texture.source.update();
        p.sprite.visible = true;
      };
      pictures.push(p);
      return p;
    }
    function dropPictures(keep) {
      pictures.splice(keep).forEach(function (p) { p.sprite.destroy({ texture: true, textureSource: true }); });
    }
    // The pieces of a frame: what was drawn up to each gap, then the rest.
    function piecesOf(d) {
      var cuts = (Array.isArray(d.under) ? d.under : []).filter(function (u) { return u && u.bitmap instanceof ImageBitmap; });
      return { gaps: cuts.map(function (u) { return String(u.gap); }),
               bitmaps: cuts.map(function (u) { return u.bitmap; }).concat(d.bitmap || []) };
    }
    function showPieces(pieces) {
      pieces.bitmaps.forEach(function (bitmap, i) {
        var p = pictures[i];
        if (!p) {
          p = addPicture();
          p.sprite.scale.set(sprite.scale.x, sprite.scale.y);
          p.sprite.zIndex = i * 10;
          av.mid.addChild(p.sprite);
        }
        p.show(bitmap);
      });
      // A pose can lack a gap for a moment. Free the memory once none is in use.
      if (!asked.length) dropPictures(pieces.bitmaps.length);
      for (var i = pieces.bitmaps.length; i < pictures.length; i++) pictures[i].sprite.visible = false;
      av.layGaps(pieces.gaps, asked);
    }

    function dispose() {
      if (disposed) return;
      disposed = true;
      clearTimeout(timer);
      port.close();
      frame.remove();
      dropPictures(0);
      reject(new Error('renderer unloaded'));
    }
    function fail(message) {
      if (disposed) return;
      if (!sprite) { reject(new Error(message)); dispose(); return; }
      av.stage.emit('event', { event: 'error', avatar: av.name, message: message });
      av.unload();
      av._showProblem(message);
    }
    function timeout(ms) {
      clearTimeout(timer);
      timer = setTimeout(function () { fail('procedural renderer timed out'); }, ms);
    }
    function play(c) {
      var name = c.name || c.group;
      if (!(av.meta.motions || []).some(function (m) { return m.name === name; })) {
        av.stage.emit('event', { event: 'error', avatar: av.name, message: 'no motion "' + name + '"' });
        return;
      }
      if (playing && c.priority === 'normal') return;
      stop('replaced');
      playing = { name: name, id: c.id, serial: ++sequence, loop: !!c.loop, seconds: 0 };
      av.motionNow = { name: name, id: c.id };
      av.stage.emit('event', { event: 'motion_start', avatar: av.name, name: name, id: c.id });
    }
    function stop(reason) {
      if (playing) av._motionEnded(reason);
      playing = null;
    }
    function update(dt) {
      if (disposed) return;
      // Leave the prior frame on screen while a replacement rig initializes.
      // The host clears cancelProcedural on failure so the old rig can resume.
      if (av.cancelProcedural && av.cancelProcedural !== dispose) return;
      clock += dt;
      if (playing) playing.seconds += dt;
      // Keep the action clock independent of the display rate. Background panels
      // do not need full-rate frames. The OBS and Spout outputs keep their own rate.
      if (preview && (document.hidden || av.stage.previewPaused)) return;
      var now = performance.now();
      if (preview && now - lastSent < (document.hasFocus() ? 32 : 120)) return;
      if (busy) { queued = true; return; }
      lastSent = now;
      queued = false;
      var F = av.frame, lip = F.lip || {};
      var raw = { FaceAngleX: F.FaceAngleX, FaceAngleY: F.FaceAngleY, FaceAngleZ: F.FaceAngleZ,
        BodyAngleX: F.BodyAngleX, BodyAngleY: F.BodyAngleY, BodyAngleZ: F.BodyAngleZ,
        EyeOpenLeft: F.eyeL, EyeOpenRight: F.eyeR, EyeLeftX: -F.EyeX, EyeRightX: -F.EyeX,
        EyeLeftY: F.EyeY, EyeRightY: F.EyeY, Brows: F.Brows, MouthOpen: F.MouthOpen,
        MouthSmile: F.MouthSmile, MouthX: F.MouthX, Breath: F.breath };
      ['A','I','U','E','O'].forEach(function (v) { raw['Voice' + v] = lip[v] || 0; });
      (spec.inputs || []).forEach(function (k) {
        if (raw[k] === undefined) raw[k] = spec.ranges && spec.ranges[k] ? spec.ranges[k][2] : 0;
      });
      for (var k in raw) values[k] = av.inputOv(k, raw[k]);
      // A held zero can cancel a keyed movement. Carry its weight and mode so
      // a rig can blend from a moving pose instead of the input's static default.
      var overrides = {};
      for (k in raw) {
        var o = av.ov && av.ov[k];
        if (o && o.isInput && o.w > 0) {
          overrides[k] = { value: o.value, mode: o.mode, weight: (o.weight == null ? 1 : o.weight) * o.w };
        }
      }
      var expressions = {};
      for (k in av.exprs) if (av.exprs[k].w > 0) expressions[k] = av.exprs[k].w;
      busy = true;
      timeout(30000);
      var packet = { type: 'draw', values: values, expressions: expressions, motion: playing,
        time: clock, overrides: overrides,
        emotion: av.emo.name, intensity: av.emo.intensity };
      asked = av.gapsInUse();
      if (asked.length) packet.gaps = asked;
      port.postMessage(packet);
    }
    // A picked pin stores its offset in the moving frame's own axes, in radii.
    // The same pin can therefore be picked in a half-size preview and resolved
    // on the full-size overlay. Keep these coordinates paired with the bitmap.
    var names = Object.keys(anchors || {}).filter(function (k) { return anchors[k].builtin; });
    var points = Object.create(null);
    function readPoints(frame) {
      for (var i = 0; i < names.length; i++) {
        var k = names[i], a = frame && frame[k], key = 'rig:' + k;
        var angle = a && a.angle != null ? a.angle : 0;
        var radius = a && a.radius != null ? a.radius : 0.05;
        if (!a || !Number.isFinite(a.x) || !Number.isFinite(a.y) || !Number.isFinite(angle) ||
            !Number.isFinite(radius) || radius <= 0 || radius > 2) {
          points[key] = null;
          continue;
        }
        var p = points[key] || (points[key] = {});
        p.x = (a.x - 0.5) * rig.width;
        p.y = (a.y - 0.5) * rig.height;
        p.r = radius * rig.height;
        p.angle = Math.atan2(Math.sin(angle), Math.cos(angle));
      }
    }
    function pickPin(g) {
      var pt = sprite.toLocal(g), best = Infinity, pin = null;
      if (Math.abs(pt.x) > rig.width / 2 || Math.abs(pt.y) > rig.height / 2) return null;
      for (var key in points) {
        var p = points[key];
        if (!p) continue;
        var x = (pt.x - p.x) / p.r, y = (pt.y - p.y) / p.r, d = x*x + y*y;
        if (d > 1 || d >= best) continue;
        best = d;
        var c = Math.cos(p.angle), s = Math.sin(p.angle);
        pin = { mesh: key, tri: [0,0,0], bary: [c*x + s*y, c*y - s*x, 0], angle0: p.angle, follow_angle: true };
      }
      return pin;
    }
    function pinFrame(pin) {
      var p = points[pin.mesh];
      if (!p) return null;
      var c = Math.cos(p.angle), s = Math.sin(p.angle), x = pin.bary[0], y = pin.bary[1];
      var local = av.node.toLocal(new PIXI.Point(p.x + p.r*(c*x - s*y), p.y + p.r*(s*x + c*y)), sprite);
      return { x: local.x, y: local.y, rot: p.angle - (pin.angle0 || 0) };
    }
    var rig = { pickPin: pickPin, pinFrame: pinFrame, pictures: pictures, frames: 0, drawMs: 0, drawAcc: 0, dispose: dispose, play: play, stop: stop, update: update, values: values };
    port.onmessage = function (ev) {
      var d = ev.data || {};
      if (disposed) { piecesOf(d).bitmaps.forEach(function (b) { b.close(); }); return; }
      if (d.type === 'error') return fail('procedural renderer failed');
      if (!sprite && d.type === 'ready') {
        if (![d.width,d.height].every(function (v) { return Number.isInteger(v) && v > 0 && v <= 4096; })) return fail('invalid renderer size');
        clearTimeout(timer);
        rig.width = d.width;
        rig.height = d.height;
        sprite = rig.sprite = addPicture().sprite;
        resolve(rig);
      } else if (sprite && busy && d.type === 'frame' && d.bitmap instanceof ImageBitmap) {
        clearTimeout(timer);
        showPieces(piecesOf(d));
        if (names.length) readPoints(d.anchors);
        rig.frames++;
        rig.drawMs = performance.now() - lastSent;
        rig.drawAcc += rig.drawMs;
        busy = false;
        if (playing && playing.serial === d.finished && !playing.loop) stop('finished');
        // Coalesce pending ticks. Submit at most one fresh pose when the worker
        // becomes free instead of waiting an extra browser frame.
        if (queued && av.procedural === rig && av.node.visible) update(0);
      }
    };
    frame.onload = function () {
      if (!disposed) frame.contentWindow.postMessage({ type: 'hexcast-renderer', version: 1 }, '*', [link.port2]);
      frame.onload = null;
    };
    timeout(90000);
    frame.src = '/avatar/api/models/' + encodeURIComponent(mid) + '/renderer' + (preview ? '#preview' : '');
    document.body.appendChild(frame);
    av.cancelProcedural = dispose;
    return loaded;
  };
})();

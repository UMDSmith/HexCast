/* Operator-installed procedural rigs. Each isolated document owns one avatar.
 * Only a single MessagePort crosses the boundary. One outstanding draw per rig
 * keeps a slow renderer from building up stale frames. */
(function () {
  'use strict';
  var HA = window.HexAvatar = window.HexAvatar || {};

  HA.loadProcedural = function (av, mid, spec) {
    var frame = document.createElement('iframe'), link = new MessageChannel(), port = link.port1;
    frame.setAttribute('sandbox', 'allow-scripts');
    frame.setAttribute('aria-hidden', 'true');
    frame.style.cssText = 'position:fixed;left:-100px;top:0;width:1px;height:1px;opacity:0;pointer-events:none;border:0';
    frame.tabIndex = -1;
    var canvas = document.createElement('canvas');
    var receiver = canvas.getContext('bitmaprenderer');
    var ctx = receiver ? null : canvas.getContext('2d');
    var preview = av.stage.role === 'preview', lastSent = -Infinity, queued = false;
    var sprite, timer, disposed = false, busy = false, sequence = 0, playing = null, values = {};
    var resolve, reject, clock = 0;
    var loaded = new Promise(function (yes, no) { resolve = yes; reject = no; });

    function dispose() {
      if (disposed) return;
      disposed = true;
      clearTimeout(timer);
      port.close();
      frame.remove();
      if (sprite) sprite.destroy({ texture: true, textureSource: true });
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
      port.postMessage({ type: 'draw', values: values, expressions: expressions, motion: playing,
        time: clock, overrides: overrides,
        emotion: av.emo.name, intensity: av.emo.intensity });
    }
    var rig = { frames: 0, drawMs: 0, dispose: dispose, play: play, stop: stop, update: update, values: values };
    port.onmessage = function (ev) {
      var d = ev.data || {};
      if (disposed) { if (d.bitmap) d.bitmap.close(); return; }
      if (d.type === 'error') return fail('procedural renderer failed');
      if (!sprite && d.type === 'ready') {
        if (![d.width,d.height].every(function (v) { return Number.isInteger(v) && v > 0 && v <= 4096; })) return fail('invalid renderer size');
        clearTimeout(timer);
        canvas.width = d.width;
        canvas.height = d.height;
        sprite = rig.sprite = new PIXI.Sprite(PIXI.Texture.from(canvas, true));
        sprite.anchor.set(0.5);
        rig.width = canvas.width;
        rig.height = canvas.height;
        resolve(rig);
      } else if (sprite && busy && d.type === 'frame' && d.bitmap instanceof ImageBitmap) {
        clearTimeout(timer);
        if (receiver) receiver.transferFromImageBitmap(d.bitmap);
        else {
          ctx.clearRect(0, 0, canvas.width, canvas.height);
          ctx.drawImage(d.bitmap, 0, 0);
          d.bitmap.close();
        }
        rig.frames++;
        rig.drawMs = performance.now() - lastSent;
        sprite.texture.source.update();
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

/* The look of the Twitch chat and the look of a captions part, one turned into the other. Used by the Captions tab and,
   when Captions is running, by the Twitch tab. p is a part: cap | now | q.
     CaptionsLook.fromChat(chat, p, {size, layout})      -> {captions key: value}
     CaptionsLook.toChat(captions, p, chat, {size, layout}) -> {chat key: value}   (chat: its settings now)
   size: the text size too. layout: the side, the alignment and the width too, so the two line up; how high they sit stays. */
(function () {
  var MAP = {font_family: '_font', text_color: '_color', font_weight: '_weight', line_height: '_line', text_transform: '_transform',
    bg_style: '_bg_style', bubble_color: '_bg', bubble_opacity: '_bg_opacity', bubble_radius: '_radius', bg_shadow: '_bg_shadow',
    bg_color2: '_bg_color2', bg_gradient_angle: '_bg_angle', bg_blur: '_bg_blur', bg_border_color: '_bg_border_color',
    bg_border_width: '_bg_border_width', bg_image_url: '_bg_image', bg_fit: '_bg_fit', bg_position: '_bg_position',
    bg_image_opacity: '_bg_image_opacity', bg_image_dim: '_bg_image_dim', bg_slice: '_bg_slice', bg_slice_width: '_bg_slice_width',
    bg_slice_repeat: '_bg_slice_repeat', bg_pad: '_bg_pad', outline: '_outline', outline_color: '_outline_color', outline_width: '_outline_width',
    shadow: '_shadow', shadow_color: '_shadow_color', shadow_opacity: '_shadow_opacity', shadow_blur: '_shadow_blur',
    shadow_x: '_shadow_x', shadow_y: '_shadow_y', animation: '_anim', anim_duration: '_anim_time', animation_out: '_out', fade_duration: '_out_time'};
  var NAME_OF = {cap: 'cap_spk', now: 'now_user'};             // the heading that is like the chat's username
  var AX = {left: 0, center: .5, right: 1}, EDGE = 8;          // (the chat's lines start 8 px inside its box)
  function round(v, n) { var f = Math.pow(10, n); return Math.round(v * f) / f; }
  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  function fromChat(v, p, o) {
    var out = {}, k, nm = NAME_OF[p]; o = o || {};
    for (k in MAP) if (k in v) out[p + MAP[k]] = v[k];
    if (v.bubble === false && !v.box_enabled) out[p + '_bg_opacity'] = 0;        // (chat without a bubble: no box; in a box of its own the panel behind it has the look)
    if (+v.font_size > 0 && 'letter_spacing' in v) out[p + '_spacing'] = round(v.letter_spacing / v.font_size, 3);   // px -> em
    if (p === 'now' && (v.accent || v.highlight_color)) out.now_accent = v.accent || v.highlight_color;
    if (nm) {
      if ('name_font_family' in v) out[nm + '_font'] = v.name_font_family;
      if ('name_weight' in v) out[nm + '_weight'] = v.name_weight;
      if ('name_transform' in v) out[nm + '_transform'] = v.name_transform;
      if (+v.font_size > 0 && +v.name_size > 0) out[nm + '_size'] = Math.round(v.name_size / v.font_size * 100);
      if (+v.name_size > 0 && 'name_letter_spacing' in v) out[nm + '_spacing'] = round(v.name_letter_spacing / v.name_size, 3);
      if (v.name_color && v.name_color_mode !== 'twitch') out[nm + '_color'] = v.name_color;
      else if ('name_color_mode' in v || 'name_color' in v) out[nm + '_color'] = '';
    }
    if (o.size && +v.font_size > 0) out[p + '_size'] = v.font_size;
    if (o.layout && v.align in AX) {
      out[p + '_anchor_x'] = v.align;
      if (p !== 'q') out[p + '_align'] = v.align;
      if (v.box_enabled) {
        var left = v.box_x * 19.2 + EDGE, w = clamp(Math.round(v.box_w * 19.2 - 2 * EDGE), 200, 1900);
        if (p !== 'q') { out[p + '_width'] = w; out[p + '_fixed_w'] = true; }
        out[p + '_x'] = clamp(round((left + AX[v.align] * w) / 19.2, 3), 0, 100);
      }
    }
    return out;
  }

  function toChat(c, p, chat, o) {
    var out = {}, k, nm = NAME_OF[p]; o = o || {};
    for (k in MAP) if ((p + MAP[k]) in c && k in chat) out[k] = c[p + MAP[k]];
    if (!chat.box_enabled) {                                   // (in a box of its own the panel behind the chat gets the look)
      out.bubble = c[p + '_bg_opacity'] > 0;
      if (!out.bubble) delete out.bubble_opacity;              // (no bubble: its strength is kept for later)
    }
    var size = o.size ? c[p + '_size'] : +chat.font_size || 28;
    if (o.size) out.font_size = size;
    out.letter_spacing = round(c[p + '_spacing'] * size, 2);
    if (nm) {
      var ns = Math.round(size * c[nm + '_size'] / 100);
      out.name_size = ns; out.name_font_family = c[nm + '_font']; out.name_weight = c[nm + '_weight'];
      out.name_transform = c[nm + '_transform']; out.name_letter_spacing = round(c[nm + '_spacing'] * ns, 2);
      if (c[nm + '_color']) { out.name_color_mode = 'custom'; out.name_color = c[nm + '_color']; }
    } else if (o.size) out.name_size = size;
    if (o.layout) {
      out.align = p === 'q' ? c.q_anchor_x : c[p + '_align'];
      if (p !== 'q') {
        var w = c[p + '_width'], left = c[p + '_x'] * 19.2 - AX[c[p + '_anchor_x']] * w;
        var x = clamp((left - EDGE) / 19.2, 0, 95), bw = clamp((left + w + EDGE) / 19.2 - x, 5, 100 - x);
        var picture = (out.bg_style === 'image' || out.bg_style === 'slice') && out.bg_image_url;
        if (chat.box_enabled) {                                  // the background goes along, as far around the lines as it was
          var bx = clamp(chat.bg_box_x + x - chat.box_x, 0, 95);
          out.bg_box_x = round(bx, 3);
          if (!picture) out.bg_box_w = round(clamp(chat.bg_box_w + bw - chat.box_w, 5, 100 - bx), 3);
        } else { out.bg_box_x = round(x, 3); out.bg_box_w = round(bw, 3); out.bg_box_y = chat.box_y; out.bg_box_h = chat.box_h; }
        out.box_enabled = true; out.box_x = round(x, 3); out.box_w = round(bw, 3);
      }
    }
    return out;
  }
  window.CaptionsLook = { fromChat: fromChat, toChat: toChat };
})();

"""The layout editor (static/layout_editor.js): its sums, the Captions and Twitch adapters it moves things with, and the
look of the Twitch chat turned into the look of the captions and back. All under node, without a page."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "catalog"
HEAD = """
  const fs = require('fs'), vm = require('vm'), POSTS = [], CFG = %s;
  const window = {}; const sb = { window, location: { origin: '' }, dispatchEvent() {}, Event: class {}, encodeURIComponent, console, Date,
    fetch: (u, o) => { if (o && o.body) POSTS.push(JSON.parse(o.body)); return Promise.resolve({ json: () => Promise.resolve(CFG[u.split('/')[1]] || {}) }); } };
  vm.createContext(sb);
  for (const f of %s) vm.runInContext(fs.readFileSync(f, 'utf8'), sb);
  const E = (window.HexLayoutEditor || {})._, L = window.HexLayout, LOOK = window.CaptionsLook, out = {};
"""


def node(files, body, cfg=None):
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node is not installed")
    script = HEAD % (json.dumps(cfg or {}), json.dumps([str(f) for f in files])) + "(async () => {" + body + "\nconsole.log(JSON.stringify(out)); })();"
    r = subprocess.run([exe, "-e", script], capture_output=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


EDITOR = ROOT / "static" / "layout_editor.js"


def test_snapping_and_lining_up():
    got = node([EDITOR], """
      const a = {kind: 'box', x: 100, y: 50, w: 400, h: 100, ax: 0, ay: 0}, b = {kind: 'box', x: 106, y: 300, w: 200, h: 50, ax: 1, ay: 1, min_w: 20, max_w: 1920};
      out.edge = E.snapTo(E.lines(b, 'x'), E.lines(a, 'x'), 7);                     // left edge to left edge
      out.far = E.snapTo(E.lines(b, 'x'), E.lines(a, 'x'), 5);
      out.kinds = E.snapTo([[100, 'mid']], [[101, 'edge']], 7);                     // a middle does not catch on an edge
      out.words = E.snapTo(E.lines({x: 90, w: 300, text: 26}, 'x'), [[118, 'text']], 7);
      out.screen = E.snapTo([[1917, 'edge']], [[1920, 'any']], 7);
      out.grid = [E.gridLine(b, 'x'), E.gridLine(a, 'x')];                          // the side it grows from
      const xs = l => l.map(o => [o.x, o.y, o.w, o.h]);
      out.left = xs(E.align('left', [a, b])); out.right = xs(E.align('right', [a, b])); out.bottom = xs(E.align('bottom', [a, b]));
      out.alone = xs(E.align('center', [a])); out.width = xs(E.align('width', [a, b]));
      out.fixed = xs(E.align('width', [a, {...b, resize: false}]));
      out.even = E.spread('x', [{x: 0, w: 100, h: 1}, {x: 700, w: 100, h: 1}, {x: 150, w: 200, h: 1}]).map(o => o.x);
    """)
    assert got["edge"]["d"] == -6 and got["edge"]["at"] == 100 and got["far"] is None and got["kinds"] is None
    assert got["words"]["d"] == 2 and got["screen"]["d"] == 3 and got["grid"] == [306, 100]
    assert got["left"] == [[100, 50, 400, 100], [100, 300, 200, 50]]
    assert got["right"][1][0] == 300 and got["bottom"][1][1] == 100
    assert got["alone"][0][0] == 760                                     # one piece on its own: with the screen
    assert got["width"][1] == [-94, 300, 400, 50]                        # as wide, and its right side (it grows from there) stayed
    assert got["fixed"][1][2] == 200
    assert got["even"] == [0, 700, 300]


def captions_config(**over):
    c = {"cap_x": 50, "cap_y": 90, "cap_width": 960, "cap_size": 50, "cap_line": 1.2, "cap_lines": 2, "cap_pad_x": 20, "cap_pad_y": 10, "cap_on": True,
         "cap_anchor_x": "center", "cap_anchor_y": "bottom", "now_x": 50, "now_y": 5, "now_width": 960, "now_size": 34, "now_lines": 3, "now_on": True,
         "now_anchor_x": "center", "now_anchor_y": "top", "q_x": 90, "q_y": 5, "q_size": 30, "q_on": True, "q_anchor_x": "center", "q_anchor_y": "middle"}
    return {**c, **over}


def test_the_captions_adapter_keeps_the_box_where_it_is():
    f = CATALOG / "captions" / "static" / "scene_layout.js"
    got = node([f], """
      const it = (await L.captions.load('')).items; out.cap = it[0]; out.q = it[2];
      await L.captions.set('', 'cap', 'anchor_x', 'left');                          // it grows to the right now: the same box
      await L.captions.set('Gaming', 'cap', 'anchor_y', 'top');
      await L.captions.move('', 'cap', {x: 10, y: 60, w: it[0].w, h: it[0].h});
      await L.captions.move('', 'cap', {x: 10, y: 60, w: 25, h: it[0].h});
      out.posts = POSTS;
    """, {"captions": {"config": captions_config()}})
    cap, posts = got["cap"], got["posts"]
    h = (50 * 1.2 * 2 + 20) / 10.8
    assert (cap["x"], cap["w"], cap["resize"]) == (25, 50, "x") and cap["y"] == pytest.approx(90 - h) and got["q"]["resize"] is False
    assert posts[0] == {"cap_anchor_x": "left", "cap_x": 25, "cap_y": 90}
    assert posts[1]["scene"] == "Gaming" and posts[1]["cap_y"] == pytest.approx(90 - h)
    assert "cap_width" not in posts[2] and posts[2]["cap_x"] == 35                 # only moved: its width is left alone
    assert posts[3]["cap_width"] == 480 and posts[3]["cap_x"] == 22.5


def test_the_chat_is_placed_by_where_its_lines_are():
    f = CATALOG / "twitch" / "static" / "scene_layout.js"
    chat = {"box_enabled": True, "box_x": 10, "box_y": 20, "box_w": 30, "box_h": 40, "bg_box_x": 9, "bg_box_y": 19, "bg_box_w": 32, "bg_box_h": 42,
            "bg_full": False, "bubble": True, "padding": 12, "align": "left", "bg_style": "slice", "bg_image_url": "/x.png"}
    got = node([f], """
      const it = (await L.twitch.load('')).items; out.items = it;
      const c = it.find(i => i.id === 'chat');
      await L.twitch.move('', 'chat', {x: c.x, y: c.y, w: c.w, h: c.h});            // put back where it is: nothing changes
      await L.twitch.move('Gaming', 'chat', {x: 0, y: 0, w: 30, h: 40});            // at the very corner: still on the screen
      await L.twitch.set('Gaming', 'events', 'text_align', 'left');
      out.posts = POSTS;
    """, {"twitch": {"chat": chat, "events": {**chat, "text_align": "center"}, "alerts": {}, "scenes": {}}})
    items = {i["id"]: i for i in got["items"]}
    assert items["chat"]["x"] == pytest.approx(10 + 8 / 19.2) and items["events"]["x"] == 10
    assert items["chat-bg"]["tied"] == "chat" and items["chat-bg"]["resize"] == "y"                 # as wide as its picture
    back = got["posts"][0]["chat"]
    assert [back[k] for k in ("box_x", "box_y", "box_w", "box_h")] == pytest.approx([10, 20, 30, 40])
    corner = got["posts"][1]["chat"]
    assert corner["box_x"] == 0 and corner["box_w"] == pytest.approx(30 + 8 / 19.2) and got["posts"][1]["scene"] == "Gaming"
    assert got["posts"][2] == {"events": {"text_align": "left"}}                    # the same in every scene


def test_the_look_goes_from_the_chat_to_the_captions_and_back():
    f = CATALOG / "captions" / "static" / "chat_look.js"
    chat = {"font_family": "Sora", "text_color": "#abcdef", "font_size": 30, "font_weight": 700, "letter_spacing": 3, "bubble": False, "bubble_opacity": 0.5,
            "bubble_color": "#112233", "name_size": 36, "name_color_mode": "twitch", "name_color": "#ff0000", "name_weight": 900, "bg_style": "glass",
            "align": "left", "box_enabled": True, "box_x": 10, "box_y": 20, "box_w": 40, "box_h": 30, "bg_box_x": 8, "bg_box_y": 18, "bg_box_w": 44, "bg_box_h": 34, "bg_image_url": ""}
    got = node([f], """
      const chat = %s;
      out.look = LOOK.fromChat(chat, 'cap'); out.all = LOOK.fromChat(chat, 'cap', {size: true, layout: true});
      out.classic = LOOK.fromChat({...chat, box_enabled: false}, 'cap', {layout: true});
      const c = {...out.all, cap_spk_transform: 'none', cap_spk_font: '', cap_spk_spacing: 0};
      out.back = LOOK.toChat(c, 'cap', chat, {size: true, layout: true});
      out.moved = LOOK.toChat({...c, cap_x: 30}, 'cap', chat, {layout: true});
      out.plain = LOOK.toChat({...c, cap_size: 60}, 'cap', chat, {});
    """ % json.dumps(chat))
    look, all_, back = got["look"], got["all"], got["back"]
    assert look["cap_font"] == "Sora" and look["cap_spacing"] == 0.1 and look["cap_bg_opacity"] == 0.5 and look["cap_spk_size"] == 120
    assert not {"cap_size", "cap_width", "cap_x", "cap_align"} & set(look)              # only when asked for
    assert (all_["cap_size"], all_["cap_align"], all_["cap_anchor_x"], all_["cap_fixed_w"], all_["cap_width"]) == (30, "left", "left", True, 752)
    assert all_["cap_x"] == pytest.approx((192 + 8) / 19.2, abs=0.001)                   # where the chat's lines start
    assert got["classic"]["cap_bg_opacity"] == 0 and "cap_width" not in got["classic"]
    for k in ("font_family", "font_size", "letter_spacing", "name_size", "bubble_color", "bubble_opacity", "align", "bg_style"):
        assert back[k] == chat[k], k
    assert back["box_x"] == pytest.approx(10, abs=0.01) and back["box_w"] == pytest.approx(40, abs=0.01) and "name_color" not in back
    assert got["moved"]["bg_box_x"] == pytest.approx(got["moved"]["box_x"] - 2, abs=0.01)   # its background goes along
    assert "font_size" not in got["plain"] and got["plain"]["letter_spacing"] == 3 and "box_x" not in got["plain"]

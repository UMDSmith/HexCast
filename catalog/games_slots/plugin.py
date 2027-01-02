"""Slot Machine add-on: registers the game with the Games plugin."""

from hexcast_plugins.games import core

from . import slots


def setup(ctx):
    core.register_game(slots.SLOTS, {
        "plugin": ctx.id, "title": "Slot Machine", "order": 90,
        "static_dir": ctx.static_dir, "static_url": ctx.static_url,
        "panel_js": "slots_panel.js", "overlay": slots.OVERLAY, "api": slots.API_DOC,
    })
    slots.SLOTS.resume()          # a roll that was on when Hexcast stopped is settled now
    ctx.include_router(slots.router)
    ctx.on_shutdown(lambda: core.unregister_game("slots"))

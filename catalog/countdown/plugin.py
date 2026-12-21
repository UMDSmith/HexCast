"""Countdown plugin: hands the module to Hexcast's plugin host."""

from . import countdown


async def scene_changed(scene):
    """OBS switched scene: the OBS Link plugin calls this in every plugin that has it."""
    await countdown.scene_changed(scene)


def setup(ctx):
    countdown.attach_countdown(ctx.app, ctx.port)


def teardown(ctx):
    countdown._cancel_media_cues()             # pending "fire this clip at 0:10" timers
    countdown.show_timer()                     # the "show the numbers again" timer of a cue that hid them

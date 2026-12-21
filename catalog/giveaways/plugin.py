"""Giveaways plugin: hands the module to Hexcast's plugin host."""

from hexcast_core import tasks
from hexcast_plugins.twitch_core import core as tc

from . import giveaways


async def scene_changed(scene):
    """OBS switched scene: the OBS Link plugin calls this in every plugin that has it."""
    await giveaways.scene_changed(scene)


def setup(ctx):
    giveaways.attach(ctx.app, ctx.port)
    ctx.on_shutdown(tc.on_chat(giveaways.on_chat))          # the entry word (!enter) while entries are open


async def teardown(ctx):
    # a draw counting down (or a winner on screen), open entries, and chat lines still on their way
    await giveaways.shutdown()
    await tasks.stop(tasks.running(giveaways.announce, giveaways.say))

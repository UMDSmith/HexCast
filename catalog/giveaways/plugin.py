"""Giveaways plugin: hands the module to Hexcast's plugin host."""

from hexcast_core import tasks

from . import giveaways


async def scene_changed(scene):
    """OBS switched scene: the OBS Link plugin calls this in every plugin that has it."""
    await giveaways.scene_changed(scene)


def setup(ctx):
    giveaways.attach(ctx.app, ctx.port)


async def teardown(ctx):
    # a draw counting down (or a winner on screen), and a chat announcement still waiting out its delay
    await giveaways.shutdown()
    await tasks.stop(tasks.running(giveaways.announce))

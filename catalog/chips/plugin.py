"""Chips plugin: hands the module to Hexcast's plugin host."""

from . import chips


async def scene_changed(scene):
    """OBS switched scene: the OBS Link plugin calls this in every plugin that has it."""
    await chips.scene_changed(scene)


def setup(ctx):
    chips.attach_chips(ctx.app, ctx.port)

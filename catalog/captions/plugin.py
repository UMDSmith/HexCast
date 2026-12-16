"""Captions plugin: hands the module to Hexcast's plugin host."""

from . import captions


async def scene_changed(scene):
    """OBS switched scene: the OBS Link plugin calls this in every plugin that has it."""
    await captions.scene_changed(scene)


def setup(ctx):
    captions.attach(ctx)
    ctx.on_shutdown(captions.detach)

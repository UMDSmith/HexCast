"""Throw plugin: hands the module to Hexcast's plugin host."""

from . import throw


def setup(ctx):
    throw.attach(ctx)
    ctx.on_shutdown(throw.detach)            # the VTube Studio connection

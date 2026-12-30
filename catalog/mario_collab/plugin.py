"""mar.io Collab plugin: hands the module to Hexcast's plugin host."""

from . import collab


def setup(ctx):
    collab.attach(ctx)
    ctx.on_shutdown(collab.detach)

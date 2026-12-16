"""Captions plugin: hands the module to Hexcast's plugin host."""

from . import captions


def setup(ctx):
    captions.attach(ctx)
    ctx.on_shutdown(captions.detach)

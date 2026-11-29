"""Chips plugin: hands the module to Hexcast's plugin host."""

from . import chips


def setup(ctx):
    chips.attach_chips(ctx.app, ctx.port)

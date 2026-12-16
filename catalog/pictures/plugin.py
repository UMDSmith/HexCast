"""Pictures - a Hexcast plugin: drag and drop pictures onto the stream, in a box you place per OBS scene."""

from . import pictures


def setup(ctx):
    pictures.STATIC_DIR = ctx.static_dir
    pictures.attach(ctx.app, ctx.config_dir, ctx.media_dir, ctx.port)


def teardown(ctx):
    pictures.detach()

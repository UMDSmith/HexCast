"""Net Dive - a Hexcast plugin: an on-screen badge that shows while your bot looks something up."""

from . import net_dive


def setup(ctx):
    net_dive.STATIC_DIR = ctx.static_dir
    net_dive.attach(ctx.app, ctx.config_dir, ctx.port, ctx.media_dir)


def teardown(ctx):
    net_dive.detach()

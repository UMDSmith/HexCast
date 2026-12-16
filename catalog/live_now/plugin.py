"""Live Now - a Hexcast plugin: the channels on your list that are live right now, as a Ticker feed."""

from . import live_now


def setup(ctx):
    live_now.STATIC_DIR = ctx.static_dir
    live_now.attach(ctx.app, ctx.config_dir, ctx.port)
    ctx.when_serving(live_now.start)


async def teardown(ctx):
    await live_now.detach()

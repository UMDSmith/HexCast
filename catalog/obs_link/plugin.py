"""OBS Link - a Hexcast plugin: one connection to OBS, shared by the plugins that need it."""

from . import obs_link

# Other plugins reach the connection through this module: ctx.plugin("obs_link").OBSC
OBSC = obs_link.OBSC


def scene() -> str:
    """The scene that is live in OBS, as last seen ("" when unknown). A plugin that wants to hear of
    changes puts a scene_changed(scene) function in its entry module."""
    return obs_link.scene()


def setup(ctx):
    obs_link.STATIC_DIR = ctx.static_dir
    obs_link.attach(ctx.app, ctx.config_dir, ctx.port)
    host = getattr(ctx, "_host", None)
    obs_link._PLUGINS = lambda: [rec.module for rec in list(getattr(host, "loaded", {}).values())]
    ctx.when_serving(obs_link.start)


async def teardown(ctx):
    await obs_link.detach()

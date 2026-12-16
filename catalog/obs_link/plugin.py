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

    def layouts():
        out = []
        for pid, rec in list(getattr(host, "loaded", {}).items()):
            c = rec.ctx
            if (c.static_dir / "scene_layout.js").is_file():
                m = c.manifest
                out.append({"id": pid, "name": getattr(m, "name", "") or pid,
                            "src": f"{c.static_url}/scene_layout.js?v={getattr(m, 'version', '')}"})
        return out
    obs_link._LAYOUTS = layouts
    ctx.when_serving(obs_link.start)


async def teardown(ctx):
    await obs_link.detach()

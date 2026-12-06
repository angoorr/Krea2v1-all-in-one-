"""Allow the RunPod Connect link to land on a static page before opening ComfyUI."""
from aiohttp import web
from server import PromptServer


@web.middleware
async def connect_link(request, handler):
    if (request.method == "GET" and request.path == "/"
            and request.headers.get("Sec-Fetch-Site") == "cross-site"
            and request.headers.get("Sec-Fetch-Mode") == "navigate"
            and request.headers.get("Sec-Fetch-Dest") == "document"):
        return web.Response(content_type="text/html", headers={"Cache-Control": "no-store"},
                            text='<!doctype html><title>ComfyUI</title>'
                                 '<a href="/">Open ComfyUI</a>')
    return await handler(request)


PromptServer.instance.app.middlewares.insert(0, connect_link)
NODE_CLASS_MAPPINGS = {}

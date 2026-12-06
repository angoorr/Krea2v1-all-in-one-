"""Public service entry point. Jupyter authenticates the destination /lab."""
from jupyter_server.auth.decorator import allow_unauthenticated
from tornado.web import RequestHandler


class LabEntry(RequestHandler):
    def prepare(self):
        # Log the first probe of each kind without logging headers, URLs or credentials.
        seen = self.settings.setdefault("runpod_entry_requests", set())
        source = "public host" if self.request.host.endswith(".proxy.runpod.net") else "other host"
        key = (self.request.method, source)
        if self.request.method in ("GET", "HEAD") and key not in seen:
            seen.add(key)
            print(f"Jupyter entry received {self.request.method} on {source}", flush=True)

    @allow_unauthenticated
    def head(self):
        self.set_header("Cache-Control", "no-store")

    @allow_unauthenticated
    def get(self):
        self.head()
        # Preserve Jupyter's supported tokenized login URL when one is supplied.
        if self.get_query_argument("token", default=None):
            self.set_header("Referrer-Policy", "no-referrer")
            self.redirect("/lab?" + self.request.query)
            return
        self.finish('<!doctype html><title>JupyterLab</title>'
                    '<meta name="referrer" content="no-referrer">'
                    '<meta http-equiv="refresh" content="0;url=/lab">'
                    '<a href="/lab">Open JupyterLab</a>')


default_handlers = [(r"/", LabEntry)]

"""Serve the single-page app for any address the API does not own, so reloading /till or /inventory works."""

from django.conf import settings
from django.http import FileResponse, Http404


def spa(request, path=""):
    index = getattr(settings, "FRONTEND_DIST", None)
    index = index / "index.html" if index else None
    if request.method not in ("GET", "HEAD") or index is None or not index.is_file():
        raise Http404
    r = FileResponse(open(index, "rb"), content_type="text/html")
    r["Cache-Control"] = "no-cache"  # a new release must show at once; the hashed assets under it cache for good
    return r

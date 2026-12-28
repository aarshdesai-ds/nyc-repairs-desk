"""Serves the manager's page, the files in the web folder.

The page comes from the same address as the API, because the login cookie
only works there. It holds no data: everything it shows comes from the API,
which checks the login.
"""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

WEB_DIR = Path(__file__).resolve().parents[3] / "web"
FILES = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
# Only this site's own files may run, and no other site may show this page
# inside its own to trick a manager into clicking a button.
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}

page_router = APIRouter(include_in_schema=False)


def _serve(name, media_type):
    """Make a function that sends one file."""
    def send():
        return FileResponse(WEB_DIR / name, media_type=media_type, headers=HEADERS)
    return send


for _path, _file in FILES.items():
    page_router.get(_path)(_serve(*_file))

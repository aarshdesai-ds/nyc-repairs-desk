"""Tests for web_page.py. What the buttons do is tried in a real browser."""

import re

import pytest
from fastapi.testclient import TestClient

from repairs_desk.api import app as api
from repairs_desk.api import web_page
from repairs_desk.cases import statuses
from repairs_desk.cases.approvals import WAITING
from repairs_desk.deadlines.deadline_checks import KIND_TEXT

SCRIPT = (web_page.WEB_DIR / "app.js").read_text(encoding="utf-8")
PAGE = (web_page.WEB_DIR / "index.html").read_text(encoding="utf-8")


def keys(name):
    """The keys of an object, or the items of a list, near the top of app.js."""
    body = re.search(rf"^const {name} = [\[{{](.*?)[\]}}];$", SCRIPT, re.S | re.M).group(1)
    return set(re.findall(r"(\w+):", body) or re.findall(r'"(\w+)"', body))


@pytest.mark.parametrize(
    "path, kind", [("/", "text/html"), ("/app.js", "text/javascript"), ("/style.css", "text/css")]
)
def test_the_files_are_served_safely_without_a_login(path, kind):
    response = TestClient(api.app).get(path)
    assert (response.status_code, response.headers["content-type"].split(";")[0]) == (200, kind)
    policy = response.headers["content-security-policy"]
    assert (
        "default-src 'none'" in policy
        and "script-src 'self';" in policy
        and "frame-ancestors 'none'" in policy
    )
    assert "unsafe" not in policy
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "path", ["/api.py", "/web/app.js", "/../api.py", "/%2e%2e/api.py", "/data/repairs.db", "/.env"]
)
def test_no_other_file_can_be_read(path):
    assert TestClient(api.app).get(path).status_code == 404


def test_the_page_knows_the_same_words_as_the_backend():
    assert keys("STATUS") == set(statuses.ALLOWED_MOVES)
    assert keys("WAITING") == WAITING
    assert keys("KIND") == set(KIND_TEXT)


def test_text_from_a_tenant_can_never_become_code():
    assert not re.search(
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\b|new Function", SCRIPT
    )
    assert not re.search(r"<script(?![^>]*src=)|\son\w+=|\sstyle=", PAGE), (
        "the safety rules block inline code"
    )
    assert set(re.findall(r'page\("([\w-]+)"\)', SCRIPT)) <= set(re.findall(r'id="([\w-]+)"', PAGE))

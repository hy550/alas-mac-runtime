import subprocess
from urllib.parse import parse_qs, urlparse

from module.webui import claude_update, lang


def test_deep_link_opens_code_session_in_checkout():
    url = urlparse(claude_update.deep_link())
    assert (url.scheme, url.netloc, url.path) == ("claude", "code", "/new")
    query = parse_qs(url.query)
    assert query["folder"] == [claude_update.ROOT]
    assert "alas-upstream-update" in query["q"][0]
    assert not query["q"][0].startswith("/")


def test_label_follows_language(monkeypatch):
    monkeypatch.setattr(lang, "LANG", "en-US")
    assert claude_update.label() == "Update by Claude"
    monkeypatch.setattr(lang, "LANG", "xx-XX")
    assert claude_update.label() == "Update by Claude"


def test_open_uses_macos_open(monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args))
    assert claude_update.open_claude_update()
    assert calls == [["/usr/bin/open", claude_update.deep_link()]]


def test_open_failure_is_reported(monkeypatch):
    def fail(args, **kw):
        raise subprocess.CalledProcessError(1, args, stderr="no handler")
    monkeypatch.setattr(subprocess, "run", fail)
    assert not claude_update.open_claude_update()

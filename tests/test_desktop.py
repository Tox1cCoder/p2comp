import re

from poe2c import character, desktop

from test_character import pob_xml, to_code


def test_page_inlines_css_and_js():
    html = desktop.page_html()
    assert "/*__CSS__*/" not in html and "/*__JS__*/" not in html
    assert "--accent" in html and "pywebviewready" in html
    # Everything is inline: no external scripts, styles or network sources.
    assert not re.search(r"<(script|link)[^>]+(src|href)=", html)
    assert "default-src 'none'" in html
    # Only the page's own <script> block may close a script tag.
    assert html.count("</script>") == 1


def test_inline_safe_escapes_closing_tags():
    assert desktop._inline_safe('x = "</script>"; y = "</style>"') == 'x = "<\\/script>"; y = "<\\/style>"'


def test_overview_without_data_reports_instead_of_raising(conn):
    out = desktop.Api().overview()
    assert out["builds"] == []
    assert "error" in out["character"]
    assert "compare" not in out


def test_overview_with_character(conn, tmp_path):
    character.configure(conn, "xarcstark", tmp_path / "missing")
    character.import_source(conn, to_code(pob_xml(level=11)))
    out = desktop.Api().overview(sync=False)
    assert out["character"]["level"] == 11
    assert out["settings"]["character"] == "xarcstark"


def test_errors_come_back_as_data(conn):
    api = desktop.Api()
    assert "error" in api.stage(10)  # no build imported
    assert "error" in api.set_character("  ")
    assert "error" in api.import_character("")
    assert "error" in api.import_character("not a pob code")


def test_prefs_round_trip(conn):
    api = desktop.Api()
    assert api.get_prefs() == {}
    assert api.set_prefs({"act_penalty": -10}) == {"ok": True}
    assert api.get_prefs() == {"act_penalty": -10}


def test_open_url_only_allows_web_links(monkeypatch):
    opened = []
    monkeypatch.setattr(desktop.webbrowser, "open", opened.append)
    api = desktop.Api()
    assert "error" in api.open_url("file:///C:/Windows/System32/calc.exe")
    assert "error" in api.open_url("javascript:alert(1)")
    assert api.open_url("https://mobalytics.gg/poe-2") == {"ok": True}
    assert opened == ["https://mobalytics.gg/poe-2"]

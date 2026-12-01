"""The static site: made from the recordings, no forms, no stray script, every link leads somewhere."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

import pytest

from notebook import eventlog, export_site, record
from notebook.web import routes
from notebook.web.staticize import staticize


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("dist")
    export_site.export_site(out, capme_build=out / "no-capme-build")  # the audit pages alone; Demo 3 is tested in test_export_capme
    return out


def files(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def html_files(root: Path) -> list[Path]:
    return sorted(root.rglob("*.html"))


class _Collect(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []
        self.ids: set[str] = set()
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        d = dict(attrs)
        self.tags.append((tag, d))
        if d.get("id"):
            self.ids.add(str(d["id"]))
        for name in ("href", "src"):
            if d.get(name):
                self.links.append(str(d[name]))


def parse(path: Path) -> _Collect:
    collector = _Collect()
    collector.feed(path.read_text(encoding="utf-8"))
    return collector


# ---- what the site is --------------------------------------------------------------------------------------------


def test_the_export_is_the_same_every_time(site: Path, tmp_path: Path) -> None:
    export_site.export_site(tmp_path / "again", capme_build=tmp_path / "no-capme-build")
    assert files(site) == files(tmp_path / "again")


def test_the_site_has_both_demos_and_every_page_kind(site: Path) -> None:
    mallet = {p.relative_to(site / "mallet").parts[0] for p in (site / "mallet").rglob("*.html")}
    assert {"index.html", "runs", "run", "compare", "cause", "refused.html", "events.html", "profile.html", "drafts.html", "draft"} <= mallet
    assert len(list((site / "mallet/run").glob("*.html"))) == 24 and len(list((site / "gada/run").glob("*.html"))) == 20
    assert len(list((site / "mallet/compare").glob("*-*.html"))) == 23
    assert (site / "index.html").is_file() and (site / "replay.js").is_file() and (site / "vercel.json").is_file()
    assert len(list((site / "mallet/draft").glob("*.html"))) == 1
    assert not (site / "gada/draft").exists(), "the gada recording has no profile draft"


def test_no_page_has_a_form_an_admin_link_an_inline_script_a_handler_or_a_local_path(site: Path) -> None:
    for page in html_files(site):
        text = page.read_text(encoding="utf-8")
        assert "<form" not in text and "/admin" not in text and "/home/" not in text and "sqlite" not in text.lower(), page
        assert not re.search(r"\son[a-z]+\s*=", text, re.IGNORECASE), page
        scripts = [d for tag, d in parse(page).tags if tag == "script"]
        assert all(d.get("src") and d.get("type") == "module" and not str(d["src"]).startswith(("http", "//")) for d in scripts), page
        assert "javascript:" not in text.lower()


def test_the_only_script_is_replay_js_and_only_on_run_pages(site: Path) -> None:
    for page in html_files(site):
        srcs = [d.get("src") for tag, d in parse(page).tags if tag == "script"]
        if "hammer" in page.relative_to(site).parts:  # the stage page has its own script; its audit pages have none
            assert srcs == (["../stage.js"] if page.name == "stage.html" else []), page
        elif page.parent.name == "run":
            assert srcs == ["../../replay.js"], page
        else:
            assert srcs == [], page


def test_every_link_and_every_fragment_leads_somewhere(site: Path) -> None:
    ids = {page: parse(page).ids for page in html_files(site)}
    for page in html_files(site):
        for link in parse(page).links:
            assert not re.match(r"[a-z]+:|//", link), (page, link)
            target, _, fragment = link.partition("#")
            target = target.partition("?")[0]  # a query such as ?demo=hammer picks a recording; the file is the page
            destination = page if not target else (page.parent / unquote(target)).resolve()
            assert destination.is_file(), (page, link)
            if fragment and destination.suffix == ".html":
                assert unquote(fragment) in ids[destination], (page, link)


def test_every_page_says_what_it_is(site: Path) -> None:
    for slug, recording in (("mallet", "joinery-mallet"), ("gada", "joinery-gada")):
        head = eventlog.verify_database(record.RECORDED_DIR / f"{recording}.sqlite3").head_hash
        for page in html_files(site / slug):
            text = page.read_text(encoding="utf-8")
            assert export_site.FOOTER in text and "Illustrative placeholder numbers" in text and head in text, page
    assert export_site.FOOTER in (site / "index.html").read_text(encoding="utf-8")


def test_the_run_pages_chain_from_the_first_run_to_the_last(site: Path) -> None:
    for slug, total in (("mallet", 24), ("gada", 20)):
        seen = [1]
        while True:
            page = parse(site / slug / "run" / f"{seen[-1]}.html")
            bar = next(d for tag, d in page.tags if d.get("id") == "replay")
            assert (bar["data-index"], bar["data-total"]) == (str(seen[-1]), str(total))
            if not bar["data-next"]:
                break
            assert (bar["data-prev"] == "") == (seen[-1] == 1)
            seen.append(int(str(bar["data-next"]).removesuffix(".html")))
        assert seen == list(range(1, total + 1))


def test_the_run_page_shows_the_model_work_and_the_engine_verdict(site: Path) -> None:
    page = (site / "mallet/run/3.html").read_text(encoding="utf-8")
    assert "Model proposals and the verifier" in page and "came out at 640 grams" in page and "from the model" in page
    assert "validator accepts this CSP" in page and "matches the run as stored" in page
    assert "Validate again" not in page, "the form that posts to the server is gone"
    conflict = (site / "mallet/run/19.html").read_text(encoding="utf-8")
    assert "handle was oak after run 18, but run 19 says it was sissoo before the change" in conflict


def test_the_dashboard_hides_where_the_database_is(site: Path) -> None:
    dashboard = (site / "mallet/index.html").read_text(encoding="utf-8")
    assert "the recorded demo" in dashboard and "intact" in dashboard and "Start the replay at run 1" in dashboard


def test_the_other_profiles_and_their_files_are_not_in_the_site(site: Path) -> None:
    text = (site / "mallet/profiles.html").read_text(encoding="utf-8")
    assert "joinery" in text and "electronics" not in text and "woodworking" not in text
    assert "joinery_grain" not in (site / "mallet/profiles.html").read_text(encoding="utf-8")


def test_the_draft_page_shows_the_approved_change_and_its_hash(site: Path) -> None:
    (page,) = (site / "mallet/draft").glob("*.html")
    text = page.read_text(encoding="utf-8")
    assert "approved" in text and "grain_type" in text and re.search(r"<code>[0-9a-f]{64}</code>", text)
    assert "Approve and save" not in text


# ---- audio ----------------------------------------------------------------------------------------------------------


def test_a_clip_is_named_on_its_page_only_when_its_file_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "source"
    (source / "audio/joinery-mallet").mkdir(parents=True)
    (source / "audio/joinery-mallet/03.mp3").write_bytes(b"not really audio")
    monkeypatch.setattr(export_site, "SITE_DIR", source)
    monkeypatch.setattr(export_site, "AUDIO_SRC", source / "audio")
    result = export_site.export_site(tmp_path / "dist")
    assert (tmp_path / "dist/audio/joinery-mallet/03.mp3").read_bytes() == b"not really audio"
    three = (tmp_path / "dist/mallet/run/3.html").read_text(encoding="utf-8")
    four = (tmp_path / "dist/mallet/run/4.html").read_text(encoding="utf-8")
    assert 'data-audio="../../audio/joinery-mallet/03.mp3"' in three and 'data-audio=""' in four
    assert [d.audio_files for d in result.demos if d.slug != "hammer"] == [1, 0]


# ---- headers and safety ---------------------------------------------------------------------------------------------


def test_the_headers_are_the_audit_uis_with_scripts_and_audio_from_the_site_itself(site: Path) -> None:
    config = json.loads((site / "vercel.json").read_text(encoding="utf-8"))
    rule = next(r for r in config["headers"] if r["source"] == "/((?!capme/|hammer/).*)")
    headers = {h["key"]: h["value"] for h in rule["headers"]}
    server = routes.SECURITY_HEADERS
    for key in ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy"):
        assert headers[key] == server[key]
    csp = headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "script-src 'self'" in csp and "media-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "form-action 'none'" in csp and "'unsafe-eval'" not in csp and "script-src 'self' 'unsafe" not in csp
    assert set(re.findall(r"([a-z-]+) ", csp.replace(";", " ;"))) >= {"default-src", "style-src", "script-src", "media-src"}


def test_an_export_will_not_empty_a_folder_it_did_not_make(tmp_path: Path) -> None:
    (tmp_path / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(export_site.ExportError, match="left alone"):
        export_site.export_site(tmp_path)
    assert (tmp_path / "keep.txt").read_text(encoding="utf-8") == "mine"


def test_exporting_again_replaces_the_old_export(tmp_path: Path) -> None:
    export_site.export_site(tmp_path / "d")
    (tmp_path / "d/stale.html").write_text("old", encoding="utf-8")
    export_site.export_site(tmp_path / "d")
    assert not (tmp_path / "d/stale.html").exists()


def test_a_missing_or_broken_recording_stops_the_export(tmp_path: Path) -> None:
    with pytest.raises(export_site.ExportError, match="No recording"):
        export_site.export_site(tmp_path / "d", recorded=tmp_path / "none")
    broken = tmp_path / "rec"
    broken.mkdir()
    shutil.copy2(record.RECORDED_DIR / "joinery-mallet.sqlite3", broken / "joinery-mallet.sqlite3")
    import sqlite3

    db = sqlite3.connect(broken / "joinery-mallet.sqlite3")
    db.execute("UPDATE events SET payload = replace(payload, 'sissoo', 'oak') WHERE seq = 1")
    db.commit()
    db.close()
    with pytest.raises(export_site.ExportError, match="does not verify"):
        export_site.export_site(tmp_path / "e", recorded=broken)


def test_exporting_changes_neither_the_recordings_nor_the_audit_ui(tmp_path: Path) -> None:
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in record.RECORDED_DIR.glob("*.sqlite3")}
    export_site.export_site(tmp_path / "d")
    assert before == {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in record.RECORDED_DIR.glob("*.sqlite3")}
    assert not list(record.RECORDED_DIR.glob("*-wal")) and not list(record.RECORDED_DIR.glob("*-shm"))


# ---- the rewriter ------------------------------------------------------------------------------------------------------


def test_a_page_with_no_form_and_no_link_to_change_comes_back_the_same() -> None:
    page = '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>T &amp; U</title><style>a > b { x: 1 }</style></head><body><main><h1>Hi &lt;there&gt; &#169;</h1><p class="a b">x<br>y</p><pre>  keep\n  this </pre><a href="#here">here</a></main></body></html>'
    assert staticize(page, lambda href: href) == page


def test_forms_go_and_everything_inside_them() -> None:
    page = '<p>before</p><form method="post" action="/x"><input name="csrf" value="1"><button>Go</button><a href="/admin/x">inner</a></form><p>after</p>'
    assert staticize(page, lambda href: href) == "<p>before</p><p>after</p>"


def test_a_link_with_no_static_page_becomes_plain_text() -> None:
    assert staticize('<p><a href="/admin/login" class="x">in</a> and <a href="/admin/runs">ok</a></p>', lambda h: "runs.html" if h.endswith("runs") else None) == \
        '<p><span class="muted">in</span> and <a href="runs.html">ok</a></p>'


def test_untrusted_text_stays_escaped() -> None:
    page = "<p>&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;q&quot;</p>"
    assert staticize(page, lambda h: h) == page
    assert "<script" not in staticize(page, lambda h: h)


def test_attribute_values_are_escaped_when_rewritten() -> None:
    assert staticize('<a href="/a" title="x &quot;y&quot; &lt;z&gt;">t</a>', lambda h: "b.html") == '<a href="b.html" title="x &quot;y&quot; &lt;z&gt;">t</a>'


def test_comments_are_dropped_and_unclosed_forms_do_not_swallow_the_rest_forever() -> None:
    assert staticize("<!-- note --><p>a</p>", lambda h: h) == "<p>a</p>"
    assert staticize("<form><p>x</p></form></form><p>y</p>", lambda h: h) == "<p>y</p>"


# ---- the script's own tests run here too -------------------------------------------------------------------------------


def test_the_replay_script_passes_its_node_tests() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    tests = sorted(str(p) for p in (Path(__file__).parent / "js").glob("*.test.mjs"))
    done = subprocess.run([node, "--test", *tests], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-500:]


# ---- the stage -------------------------------------------------------------------------------------------------------


def test_the_stage_pairs_every_sentence_with_a_phone_screen_and_an_audit_page(site: Path) -> None:
    stage = (site / "hammer/stage.html").read_text(encoding="utf-8")
    steps = re.findall(r'class="step" data-step="(\d+)" data-src="([^"]+)"', stage)
    assert len(steps) == 10 and [int(n) for n, _ in steps] == list(range(1, 11))
    for number, src in steps:
        assert (site / "hammer" / src).is_file(), src
        assert f'id="ph-{number}"' in stage
    assert 'src="about:' not in stage and "frame-src" not in stage


def test_only_the_hammer_folder_may_be_framed_and_only_by_this_site(site: Path) -> None:
    rules = {r["source"]: {h["key"]: h["value"] for h in r["headers"]} for r in json.loads((site / "vercel.json").read_text(encoding="utf-8"))["headers"]}
    framed = next(v for k, v in rules.items() if k.startswith("/hammer/(("))
    stage = rules["/hammer/stage.html"]
    other = next(v for k, v in rules.items() if k.startswith("/((?!capme/|hammer/"))
    assert framed["X-Frame-Options"] == "SAMEORIGIN" and "frame-ancestors 'self'" in framed["Content-Security-Policy"]
    assert "frame-src 'self'" in stage["Content-Security-Policy"] and "frame-src" not in framed["Content-Security-Policy"]
    assert other["X-Frame-Options"] == "DENY" and "frame-ancestors 'none'" in other["Content-Security-Policy"]


def test_the_tamper_page_shows_an_intact_log_and_an_edited_copy_that_fails(site: Path) -> None:
    page = (site / "hammer/tamper.html").read_text(encoding="utf-8")
    assert "verifies" in page and "does not verify" in page and "was changed after it was logged" in page
    assert "100 inch" in page and "10 inch" in page


def test_a_real_phone_screenshot_is_shown_when_one_exists(site: Path) -> None:
    stage = (site / "hammer/stage.html").read_text(encoding="utf-8")
    shots = re.findall(r'<img src="([^"]+)"', stage)
    assert shots and all((site / "hammer" / s).is_file() for s in shots)
    assert "img-src 'self'" in next(
        h["value"] for r in json.loads((site / "vercel.json").read_text(encoding="utf-8"))["headers"] if r["source"] == "/hammer/stage.html"
        for h in r["headers"] if h["key"] == "Content-Security-Policy"
    )

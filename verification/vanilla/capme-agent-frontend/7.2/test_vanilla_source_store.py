"""Vanilla tests for the SourceStore (Req 12.4, 12.7, 12.10; also 12.1, 12.3, 12.5, 12.6, 12.9)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from capme.sources.indexer import ScanConfig, SourceFolder, scan_folders
from capme.sources.segments import segment_text
from capme.sources.store import LocalFileSourceStore

pytestmark = pytest.mark.asyncio


def make_store(tmp_path: Path, **kw: object) -> LocalFileSourceStore:
    return LocalFileSourceStore(
        "proj", tmp_path / "snaps", tmp_path / "l4.db", **kw  # type: ignore[arg-type]
    )


def folder(tmp_path: Path) -> Path:
    d = tmp_path / "docs"
    d.mkdir()
    return d


# --- 12.1 -----------------------------------------------------------------------------------


async def test_source_id_is_sha256_of_content(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    rec = await store.register("a.txt", "hello world")
    assert rec.source_id == hashlib.sha256(b"hello world").hexdigest()
    assert (await store.resolve("a.txt")) is not None


# --- 12.4 skips -----------------------------------------------------------------------------


async def test_invalid_utf8_is_skipped_with_reason(tmp_path: Path) -> None:
    d = folder(tmp_path)
    (d / "bad.txt").write_bytes(b"\xff\xfe\x00bad\x80")
    (d / "ok.txt").write_text("fine text here.")
    store = make_store(tmp_path)
    report = await scan_folders(store, [SourceFolder(d)])
    assert report.indexed == ["ok.txt"]
    skips = await store.skips()
    assert [s.path for s in skips] == ["bad.txt"]
    assert skips[0].reason
    assert await store.resolve("bad.txt") is None


async def test_empty_file_has_no_extractable_text(tmp_path: Path) -> None:
    d = folder(tmp_path)
    (d / "empty.md").write_text("   \n\n")
    store = make_store(tmp_path)
    await scan_folders(store, [SourceFolder(d)])
    assert [s.path for s in await store.skips()] == ["empty.md"]
    assert await store.resolve("empty.md") is None


async def test_non_pdf_garbage_pdf_is_skipped(tmp_path: Path) -> None:
    d = folder(tmp_path)
    (d / "broken.pdf").write_bytes(b"not a pdf at all")
    store = make_store(tmp_path)
    await scan_folders(store, [SourceFolder(d)])
    assert [s.path for s in await store.skips()] == ["broken.pdf"]


async def test_file_over_per_file_limit_is_skipped(tmp_path: Path) -> None:
    d = folder(tmp_path)
    (d / "big.txt").write_text("x" * 100)
    (d / "small.txt").write_text("tiny file.")
    store = make_store(tmp_path)
    report = await scan_folders(store, [SourceFolder(d)], ScanConfig(file_max=50))
    assert report.indexed == ["small.txt"]
    assert [s.path for s in await store.skips()] == ["big.txt"]


async def test_file_at_per_file_limit_is_indexed(tmp_path: Path) -> None:
    d = folder(tmp_path)
    (d / "edge.txt").write_text("y" * 50)
    store = make_store(tmp_path)
    report = await scan_folders(store, [SourceFolder(d)], ScanConfig(file_max=50))
    assert report.indexed == ["edge.txt"]
    assert await store.skips() == []


async def test_project_limit_skips_file_that_would_exceed(tmp_path: Path) -> None:
    d = folder(tmp_path)
    (d / "a.txt").write_text("a" * 60)
    (d / "b.txt").write_text("b" * 60)
    store = make_store(tmp_path)
    report = await scan_folders(store, [SourceFolder(d)], ScanConfig(project_max=100))
    assert report.indexed == ["a.txt"]
    assert [s.path for s in await store.skips()] == ["b.txt"]


async def test_skip_list_is_replaced_by_each_scan(tmp_path: Path) -> None:
    d = folder(tmp_path)
    bad = d / "bad.txt"
    bad.write_bytes(b"\xff\xfe")
    store = make_store(tmp_path)
    await scan_folders(store, [SourceFolder(d)])
    assert len(await store.skips()) == 1
    bad.write_text("now valid text.")
    await scan_folders(store, [SourceFolder(d)])
    assert await store.skips() == []
    assert await store.resolve("bad.txt") is not None


# --- 12.2, 12.3, 12.5 -----------------------------------------------------------------------


async def test_titles_relative_and_label_prefixed_with_several_folders(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    (a / "sub").mkdir(parents=True)
    b.mkdir()
    (a / "sub" / "x.txt").write_text("alpha.")
    (b / "y.txt").write_text("beta.")
    store = make_store(tmp_path)
    await scan_folders(store, [SourceFolder(a, "A"), SourceFolder(b, "B")])
    assert await store.resolve("A/sub/x.txt") is not None
    assert await store.resolve("B/y.txt") is not None

    single = make_store(tmp_path / "other") if (tmp_path / "other").mkdir() is None else None
    assert single is not None
    await scan_folders(single, [SourceFolder(a, "A")])
    assert await single.resolve("sub/x.txt") is not None


async def test_unlisted_extensions_ignored_and_git_node_modules_skipped(tmp_path: Path) -> None:
    d = folder(tmp_path)
    (d / ".git").mkdir()
    (d / ".git" / "c.txt").write_text("git stuff.")
    (d / "node_modules").mkdir()
    (d / "node_modules" / "m.js").write_text("module.exports = 1;")
    (d / "img.png").write_bytes(b"\x89PNG")
    (d / "keep.md").write_text("keep me.")
    (d / "secret.log").write_text("ignored by pattern")
    store = make_store(tmp_path)
    report = await scan_folders(store, [SourceFolder(d)], ScanConfig(ignore_patterns=("*.log",)))
    assert report.indexed == ["keep.md"]


# --- 12.7 changes ---------------------------------------------------------------------------


async def test_changed_content_adds_snapshot_and_keeps_old(tmp_path: Path) -> None:
    d = folder(tmp_path)
    f = d / "n.txt"
    f.write_text("version one.")
    store = make_store(tmp_path)
    await scan_folders(store, [SourceFolder(d)])
    first = await store.resolve("n.txt")
    assert first is not None

    f.write_text("version two is longer.")
    report = await scan_folders(store, [SourceFolder(d)])
    assert report.indexed == ["n.txt"]
    second = await store.resolve("n.txt")
    assert second is not None and second.source_id != first.source_id

    history = await store.history("n.txt")
    assert [h.source_id for h in history] == [first.source_id, second.source_id]
    assert await store.read_bytes(first.source_id, 0, first.byte_length) == b"version one."


async def test_unchanged_file_is_not_reindexed(tmp_path: Path) -> None:
    d = folder(tmp_path)
    (d / "n.txt").write_text("stable text.")
    store = make_store(tmp_path)
    await scan_folders(store, [SourceFolder(d)])
    report = await scan_folders(store, [SourceFolder(d)])
    assert report.indexed == []
    assert report.unchanged == ["n.txt"]
    assert len(await store.history("n.txt")) == 1


async def test_touch_without_content_change_keeps_single_snapshot(tmp_path: Path) -> None:
    import os

    d = folder(tmp_path)
    f = d / "n.txt"
    f.write_text("same content.")
    store = make_store(tmp_path)
    await scan_folders(store, [SourceFolder(d)])
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    report = await scan_folders(store, [SourceFolder(d)])
    assert report.indexed == []
    assert len(await store.history("n.txt")) == 1


async def test_offsets_into_old_snapshot_stay_valid_after_change(tmp_path: Path) -> None:
    d = folder(tmp_path)
    f = d / "n.txt"
    f.write_text("Intro line. The answer is 42. Done.")
    store = make_store(tmp_path)
    await scan_folders(store, [SourceFolder(d)])
    spans = await store.search("answer")
    assert spans
    sp = spans[0]
    f.write_text("Completely different content now.")
    await scan_folders(store, [SourceFolder(d)])
    got = await store.read_bytes(sp.source_id, sp.byte_start, sp.byte_end)
    assert got.decode("utf-8") == sp.text


# --- 12.6 / 12.10 span fidelity -------------------------------------------------------------


async def test_search_span_bytes_equal_text(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    text = "Première phrase. 日本語のテキスト、ここにあります。 Emoji 😀 appears here.\n\nSecond para."
    await store.register("u.txt", text)
    for q in ("Première", "emoji", "para", "Second"):
        for sp in await store.search(q):
            raw = await store.read_bytes(sp.source_id, sp.byte_start, sp.byte_end)
            assert raw.decode("utf-8") == sp.text
            assert sp.source_title == "u.txt"


async def test_search_respects_limit_and_default_cap(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    await store.register("many.txt", " ".join(f"Sentence {i} mentions needle." for i in range(40)))
    assert len(await store.search("needle")) == 12
    assert len(await store.search("needle", limit=3)) == 3
    small = make_store(tmp_path / "x") if (tmp_path / "x").mkdir() is None else None
    assert small is not None


async def test_search_with_no_words_returns_nothing(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    await store.register("a.txt", "some text.")
    assert await store.search("   ") == []
    assert await store.search("!!!") == []


async def test_search_ignores_other_projects(tmp_path: Path) -> None:
    s1 = make_store(tmp_path)
    s2 = LocalFileSourceStore("other", tmp_path / "snaps", tmp_path / "l4.db")
    await s1.register("a.txt", "shared needle text.")
    assert await s2.search("needle") == []


def test_segment_offsets_on_char_boundaries_multibyte() -> None:
    text = "héllo wörld. ünïcode 日本 text!\n\n😀 end"
    raw = text.encode("utf-8")
    segs = segment_text(text)
    assert segs
    for s in segs:
        assert raw[s.byte_start : s.byte_end].decode("utf-8") == s.text
    for a, b in zip(segs, segs[1:]):
        assert a.byte_end <= b.byte_start


def test_long_text_is_capped_and_still_faithful() -> None:
    text = "日" * 2000
    raw = text.encode("utf-8")
    segs = segment_text(text, max_chars=800)
    assert len(segs) == 3
    assert "".join(s.text for s in segs) == text
    for s in segs:
        assert raw[s.byte_start : s.byte_end].decode("utf-8") == s.text


def test_segment_rejects_nonpositive_max() -> None:
    with pytest.raises(ValueError):
        segment_text("abc", max_chars=0)


async def test_sync_view_reads_current_titles(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    rec = await store.register("a.txt", "abcdef.")
    view = store.view
    r = view.resolve("a.txt")
    assert r is not None and r.source_id == rec.source_id and r.byte_length == 7
    assert view.read_bytes(rec.source_id, 1, 3) == b"bc"
    assert view.resolve("missing.txt") is None
    with pytest.raises(KeyError):
        view.length("0" * 64)
    with pytest.raises(ValueError):
        view.read_bytes(rec.source_id, 0, 100)


# --- 12.8 retention -------------------------------------------------------------------------


async def test_prune_removes_unreferenced_old_snapshot_but_not_current(tmp_path: Path) -> None:
    store = make_store(tmp_path, clock=lambda: 1000.0)
    old = await store.register("a.txt", "old text.")
    cur = await store.register("a.txt", "new text.")
    deleted = await store.prune(older_than_ms=10**13)
    assert old.source_id in deleted
    assert cur.source_id not in deleted
    assert (tmp_path / "snaps" / cur.source_id).exists()
    assert not (tmp_path / "snaps" / old.source_id).exists()


# --- 12.9 read-only -------------------------------------------------------------------------


async def test_scan_does_not_modify_source_folder(tmp_path: Path) -> None:
    d = folder(tmp_path)
    (d / "a.txt").write_text("content a.")
    (d / "bad.txt").write_bytes(b"\xff")
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in d.iterdir()}
    store = make_store(tmp_path)
    await scan_folders(store, [SourceFolder(d)])
    await scan_folders(store, [SourceFolder(d)])
    after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in d.iterdir()}
    assert before == after

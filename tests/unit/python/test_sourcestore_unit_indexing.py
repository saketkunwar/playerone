"""Task 7.2 unit tests: Req 12.2 to 12.5, 12.6, 12.8, 12.9 and the textslice wiring."""
from __future__ import annotations

import asyncio
import os
import stat
import time
from pathlib import Path
from typing import Any, cast

import pytest

from capme.llm.provider import LLMProvider
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.extract import (
    REASON_NO_TEXT,
    REASON_NOT_UTF8,
    REASON_PROJECT_FULL,
    REASON_TOO_LARGE,
)
from capme.sources.indexer import ScanConfig, SourceFolder, is_ignored, scan_folders
from capme.sources.store import LocalFileSourceStore, SourceStoreError

PID = "00000000-0000-4000-8000-0000000000aa"


def make_store(tmp: Path, **kw: Any) -> LocalFileSourceStore:
    return LocalFileSourceStore(PID, tmp / "data" / "sources", tmp / "l4.db", **kw)


def write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        content = content.encode("utf-8")
    path.write_bytes(content)


def make_pdf(pages: list[str]) -> bytes:
    """A minimal PDF with one text line per page (empty string = blank page)."""
    objs: list[bytes] = []
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    font_id = 3 + 2 * n
    for i, text in enumerate(pages):
        content_id = 4 + 2 * i
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents {content_id} 0 R"
            f" /Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode()
        )
        stream = f"BT /F1 18 Tf 20 100 Td ({text}) Tj ET".encode() if text else b""
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def scan(store: LocalFileSourceStore, folders: list[SourceFolder], **cfg: Any) -> Any:
    return asyncio.run(scan_folders(store, folders, ScanConfig(**cfg)))


def titles(store: LocalFileSourceStore) -> dict[str, str]:
    return asyncio.run(store.load_titles())


# --- 12.2 extensions and PDF -------------------------------------------------------------


def test_12_2_indexes_listed_extensions_and_code_extensions_from_config(tmp_path: Path) -> None:
    root = tmp_path / "src1"
    for name in ("a.txt", "b.md", "c.markdown", "d.rst", "e.csv", "f.json", "g.yaml", "h.yml", "i.toml"):
        write(root / name, f"content of {name}")
    write(root / "code.py", "print('py')")
    write(root / "code.zig", "const x = 1;")
    write(root / "image.png", b"\x89PNG")
    store = make_store(tmp_path)
    report = scan(store, [SourceFolder(root)], code_extensions=frozenset({".py", ".zig"}))
    assert sorted(titles(store)) == sorted(
        ["a.txt", "b.md", "c.markdown", "d.rst", "e.csv", "f.json", "g.yaml", "h.yml", "i.toml", "code.py", "code.zig"]
    )
    assert "image.png" not in titles(store)
    assert not report.skipped


def test_12_2_code_extension_not_in_config_is_not_indexed(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "x.py", "print(1)")
    write(root / "y.txt", "text")
    store = make_store(tmp_path)
    scan(store, [SourceFolder(root)], code_extensions=frozenset({".rs"}))
    assert list(titles(store)) == ["y.txt"]


def test_12_2_pdf_text_has_page_marker_before_each_page(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "doc.pdf", make_pdf(["First page words", "Second page words"]))
    store = make_store(tmp_path)
    scan(store, [SourceFolder(root)])
    rec = asyncio.run(store.resolve("doc.pdf"))
    assert rec is not None and rec.kind == "PDF_TEXT"
    text = asyncio.run(store.read_bytes(rec.source_id, 0, rec.byte_length)).decode("utf-8")
    lines = text.splitlines()
    assert lines[0] == "[page 1]"
    assert "First page words" in text and "Second page words" in text
    assert text.index("[page 1]") < text.index("First page words") < text.index("[page 2]")
    assert text.index("[page 2]") < text.index("Second page words")
    assert text.count("[page ") == 2


def test_12_2_text_file_stored_as_its_utf8_bytes(tmp_path: Path) -> None:
    root = tmp_path / "s"
    raw = "café 東京 🙂\r\nline".encode()
    write(root / "n.txt", raw)
    store = make_store(tmp_path)
    scan(store, [SourceFolder(root)])
    rec = asyncio.run(store.resolve("n.txt"))
    assert rec is not None
    assert asyncio.run(store.read_bytes(rec.source_id, 0, rec.byte_length)) == raw


# --- 12.3 titles ------------------------------------------------------------------------


def test_12_3_single_folder_title_is_relative_path(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "sub" / "deep" / "a.txt", "alpha")
    store = make_store(tmp_path)
    scan(store, [SourceFolder(root, "docs")])
    assert list(titles(store)) == ["sub/deep/a.txt"]


def test_12_3_several_folders_prefix_the_label(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    write(a / "x.txt", "in a")
    write(b / "sub" / "x.txt", "in b")
    store = make_store(tmp_path)
    scan(store, [SourceFolder(a, "alpha"), SourceFolder(b, "beta")])
    assert sorted(titles(store)) == ["alpha/x.txt", "beta/sub/x.txt"]


def test_12_3_several_folders_need_distinct_labels(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    write(a / "x.txt", "1")
    write(b / "x.txt", "2")
    store = make_store(tmp_path)
    with pytest.raises(ValueError):
        scan(store, [SourceFolder(a, "same"), SourceFolder(b, "same")])


# --- 12.4 skips with reasons -------------------------------------------------------------


def test_12_4_skip_reasons_are_listed(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "ok.txt", "fine")
    write(root / "bad.txt", b"\xff\xfe\xfa not utf8")
    write(root / "blank.txt", "   \n\t ")
    write(root / "big.txt", "x" * 5000)
    write(root / "blank.pdf", make_pdf([""]))
    write(root / "junk.pdf", b"not a pdf at all")
    store = make_store(tmp_path)
    scan(store, [SourceFolder(root)], file_max=1000)
    skips = {s.path: s.reason for s in asyncio.run(store.skips())}
    assert skips == {
        "bad.txt": REASON_NOT_UTF8,
        "blank.txt": REASON_NO_TEXT,
        "big.txt": REASON_TOO_LARGE,
        "blank.pdf": REASON_NO_TEXT,
        "junk.pdf": REASON_NO_TEXT,
    }
    assert list(titles(store)) == ["ok.txt"]


def test_12_4_project_limit_skips_the_file_that_would_exceed_it(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "a.txt", "a" * 60)
    write(root / "b.txt", "b" * 60)
    write(root / "c.txt", "c" * 30)
    store = make_store(tmp_path)
    scan(store, [SourceFolder(root)], project_max=100)
    skips = {s.path: s.reason for s in asyncio.run(store.skips())}
    assert skips == {"b.txt": REASON_PROJECT_FULL}
    assert sorted(titles(store)) == ["a.txt", "c.txt"]


def test_12_4_defaults_are_20mib_and_2gib() -> None:
    cfg = ScanConfig()
    assert cfg.file_max == 20 * 1024**2
    assert cfg.project_max == 2 * 1024**3


def test_12_4_skip_list_is_replaced_by_the_next_scan(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "bad.txt", b"\xff\xff")
    store = make_store(tmp_path)
    scan(store, [SourceFolder(root)])
    assert [s.path for s in asyncio.run(store.skips())] == ["bad.txt"]
    write(root / "bad.txt", "now valid")
    scan(store, [SourceFolder(root)])
    assert asyncio.run(store.skips()) == []
    assert "bad.txt" in titles(store)


# --- 12.5 directories skipped -------------------------------------------------------------


def test_12_5_skips_git_node_modules_and_ignore_patterns(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "keep.txt", "keep")
    write(root / ".git" / "config.txt", "git")
    write(root / "node_modules" / "pkg" / "readme.md", "npm")
    write(root / "pkg" / "node_modules" / "r.md", "nested")
    write(root / "build" / "out.txt", "built")
    write(root / "notes.log.txt", "log")
    write(root / "secret.txt", "s")
    store = make_store(tmp_path)
    scan(store, [SourceFolder(root)], ignore_patterns=("build/", "*.log.txt", "secret.txt"))
    assert list(titles(store)) == ["keep.txt"]


def test_12_5_ignore_pattern_matching() -> None:
    assert is_ignored("a/build/x.txt", ["build"])
    assert is_ignored("a/x.tmp", ["*.tmp"])
    assert not is_ignored("a/x.txt", ["*.tmp", "# comment", ""])


def test_12_5_critical_scopes_are_skipped_except_the_source_folder_itself(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    write(project / "docs" / "a.txt", "docs")
    write(project / "prod" / "deploy.txt", "prod")
    write(project / "svc" / "billing" / "b.txt", "billing")
    write(project / "docs" / "prod" / "inner.txt", "inner prod")
    store = make_store(tmp_path)
    # Source folder is the project root; scopes prod/** and */billing/** apply inside it.
    scan(
        store,
        [SourceFolder(project)],
        critical_scopes=("prod/**", "*/billing/**"),
        project_root=project,
    )
    assert sorted(titles(store)) == ["docs/a.txt", "docs/prod/inner.txt"]


def test_12_5_a_scope_that_contains_the_source_folder_does_not_hide_it(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    write(project / "prod" / "docs" / "a.txt", "ok")
    write(project / "prod" / "docs" / "billing" / "b.txt", "hidden")
    store = make_store(tmp_path)
    scan(
        store,
        [SourceFolder(project / "prod" / "docs")],
        critical_scopes=("prod/**", "prod/docs/billing/**"),
        project_root=project,
    )
    assert list(titles(store)) == ["a.txt"]


# --- 12.7 incremental -------------------------------------------------------------------


def test_12_7_unchanged_files_are_not_read_and_changes_add_snapshots(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "a.txt", "first version")
    store = make_store(tmp_path)
    r1 = scan(store, [SourceFolder(root)])
    assert r1.indexed == ["a.txt"]
    r2 = scan(store, [SourceFolder(root)])
    assert r2.unchanged == ["a.txt"] and not r2.indexed
    write(root / "a.txt", "second version!")
    os.utime(root / "a.txt", ns=(1, 2))
    r3 = scan(store, [SourceFolder(root)])
    assert r3.indexed == ["a.txt"]
    hist = asyncio.run(store.history("a.txt"))
    assert len(hist) == 2 and hist[0].source_id != hist[1].source_id
    # same size and different mtime but same bytes: hashed, no new snapshot
    os.utime(root / "a.txt", ns=(5, 6))
    r4 = scan(store, [SourceFolder(root)])
    assert r4.unchanged == ["a.txt"]
    assert len(asyncio.run(store.history("a.txt"))) == 2


# --- 12.9 read-only ---------------------------------------------------------------------


def _tree_state(root: Path) -> dict[str, tuple[int, int, bytes]]:
    out: dict[str, tuple[int, int, bytes]] = {}
    for p in sorted(root.rglob("*")):
        st = p.stat()
        out[str(p.relative_to(root))] = (st.st_mtime_ns, stat.S_IMODE(st.st_mode), p.read_bytes() if p.is_file() else b"")
    return out


def test_12_9_scan_does_not_modify_the_source_folder(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "a.txt", "alpha")
    write(root / "sub" / "b.pdf", make_pdf(["pdf words"]))
    write(root / "sub" / "bad.txt", b"\xff")
    write(root / ".git" / "x.txt", "g")
    before = _tree_state(root)
    store = make_store(tmp_path)
    scan(store, [SourceFolder(root)])
    scan(store, [SourceFolder(root)])
    assert _tree_state(root) == before
    assert sorted(p.name for p in root.rglob("*")) == sorted(
        ["a.txt", "sub", "b.pdf", "bad.txt", ".git", "x.txt"]
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_12_9_scan_works_on_a_read_only_tree(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "sub" / "a.txt", "alpha")
    os.chmod(root / "sub" / "a.txt", 0o444)
    os.chmod(root / "sub", 0o555)
    os.chmod(root, 0o555)
    try:
        store = make_store(tmp_path)
        scan(store, [SourceFolder(root)])
        assert list(titles(store)) == ["sub/a.txt"]
    finally:
        os.chmod(root, 0o755)
        os.chmod(root / "sub", 0o755)


# --- 12.6 search ------------------------------------------------------------------------


def test_12_6_search_returns_at_most_the_limit_with_faithful_spans(tmp_path: Path) -> None:
    root = tmp_path / "s"
    for i in range(20):
        write(root / f"f{i}.txt", f"The café report number {i} mentions 東京 budgets. Other words here.")
    store = make_store(tmp_path)
    scan(store, [SourceFolder(root)])
    spans = asyncio.run(store.search("budgets"))
    assert len(spans) == 12
    for sp in spans:
        assert sp.source_title is not None
        raw = asyncio.run(store.read_bytes(sp.source_id, sp.byte_start, sp.byte_end))
        assert raw.decode("utf-8") == sp.text
        assert "budgets" in sp.text
    assert len(asyncio.run(store.search("budgets", limit=3))) == 3
    assert asyncio.run(store.search("   ")) == []
    assert asyncio.run(store.search('"; DROP TABLE x --')) == []


def test_12_6_search_is_scoped_to_the_project_and_current_title(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    other = LocalFileSourceStore("11111111-1111-4111-8111-111111111111", store.snapshot_dir, store.db_path)
    asyncio.run(store.register("a.txt", "zebra stripes."))
    asyncio.run(other.register("b.txt", "zebra herd."))
    assert [s.source_title for s in asyncio.run(store.search("zebra"))] == ["a.txt"]
    asyncio.run(store.register("a.txt", "giraffe necks."))
    assert asyncio.run(store.search("zebra")) == []
    assert [s.source_title for s in asyncio.run(store.search("giraffe"))] == ["a.txt"]


# --- 12.8 retention across CSP / Turn_Record / L4 spans --------------------------------


def _old_and_new(store: LocalFileSourceStore) -> tuple[str, str]:
    old = asyncio.run(store.register("a.txt", "old text one."))
    new = asyncio.run(store.register("a.txt", "new text two."))
    return old.source_id, new.source_id


def test_12_8_prune_removes_uncited_history_but_keeps_current(tmp_path: Path) -> None:
    store = make_store(tmp_path, l3_path=tmp_path / "l3.db")
    old, new = _old_and_new(store)
    deleted = asyncio.run(store.prune(int(time.time() * 1000) + 10_000))
    assert deleted == [old]
    assert not (store.snapshot_dir / old).exists()
    assert (store.snapshot_dir / new).exists()
    assert asyncio.run(store.resolve("a.txt")) is not None


def test_12_8_snapshot_cited_by_a_stored_csp_is_kept(tmp_path: Path) -> None:
    store = make_store(tmp_path, l3_path=tmp_path / "l3.db")
    old, new = _old_and_new(store)
    asyncio.run(store.cite("msg-1", [old]))
    assert old in asyncio.run(store.cited_source_ids())
    assert asyncio.run(store.prune(int(time.time() * 1000) + 10_000)) == []
    assert asyncio.run(store.read_bytes(old, 0, 3)) == b"old"
    assert [r.source_id for r in asyncio.run(store.history("a.txt"))] == [old, new]


def test_12_8_cite_without_l3_raises(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    with pytest.raises(SourceStoreError):
        asyncio.run(store.cite("m", ["x"]))


def test_12_8_snapshot_cited_by_turn_record_or_provenance_span_is_kept(tmp_path: Path) -> None:
    l3_path = tmp_path / "l3.db"
    store = make_store(tmp_path, l3_path=l3_path)
    old, _new = _old_and_new(store)
    third = asyncio.run(store.register("b.txt", "bee one."))
    fourth = asyncio.run(store.register("b.txt", "bee two."))
    fifth = asyncio.run(store.register("c.txt", "see one."))
    sixth = asyncio.run(store.register("c.txt", "see two."))

    async def seed() -> None:
        l3 = await L3Store.open(l3_path)
        try:
            await l3.execute(
                "INSERT INTO turn_record_spans (agent_session_id, turn_index, source_id, byte_start,"
                " byte_end) VALUES ('s', 1, ?, 0, 3)",
                (third.source_id,),
            )
        finally:
            await l3.close()
        l4 = await L4Store.open(store.db_path)
        try:
            await l4.execute(
                "INSERT INTO provenance_spans (message_id, span_id, source_id, source_title, byte_start,"
                " byte_end, tx_from_ms) VALUES ('m', 's', ?, 'c.txt', 0, 3, 0)",
                (fifth.source_id,),
            )
        finally:
            await l4.close()

    asyncio.run(seed())
    deleted = asyncio.run(store.prune(int(time.time() * 1000) + 10_000))
    assert deleted == [old]
    for kept in (third, fourth, fifth, sixth):
        assert (store.snapshot_dir / kept.source_id).exists()


def test_12_8_scan_after_prune_reindexes_a_pruned_title_history(tmp_path: Path) -> None:
    root = tmp_path / "s"
    write(root / "a.txt", "one fish.")
    store = make_store(tmp_path, l3_path=tmp_path / "l3.db")
    scan(store, [SourceFolder(root)])
    write(root / "a.txt", "two fish.")
    os.utime(root / "a.txt", ns=(7, 8))
    scan(store, [SourceFolder(root)])
    assert len(asyncio.run(store.prune(int(time.time() * 1000) + 10_000))) == 1
    assert [r.byte_length for r in asyncio.run(store.history("a.txt"))] == [9]


# --- wiring -------------------------------------------------------------------------------


def test_textslice_uses_the_project_scoped_view(tmp_path: Path) -> None:
    from capme.bridge.journal import Journal
    from capme.bridge.server import CapmeBridge
    from capme.csp.sources import SourceReader
    from capme.sessions import SessionManager
    from capme.textslice import NoSources, attach_text_slice

    async def go() -> None:
        sessions = SessionManager(idle_s=60)
        journal = Journal(tmp_path / "l3.db")
        bridge = CapmeBridge(journal=journal, sessions=sessions)
        store = make_store(tmp_path)
        await store.register("a.txt", "hello world.")
        await store.load_titles()
        slice_ = attach_text_slice(
            bridge, sessions, cast(LLMProvider, object()), source_store=store
        )
        reader = cast(SourceReader, slice_.pipeline._sources)  # noqa: SLF001
        assert not isinstance(reader, NoSources)
        ref = reader.resolve("a.txt")
        assert ref is not None and reader.read_bytes(ref.source_id, 0, 5) == b"hello"
        assert reader.resolve("other.txt") is None
        table = slice_.pipeline._source_table()  # noqa: SLF001
        assert [(r.title, r.length) for r in table] == [("a.txt", 12)]
        # a source registered later is visible without rebuilding the slice
        await store.register("b.txt", "more.")
        assert reader.resolve("b.txt") is not None
        await journal.close()

    asyncio.run(go())


def test_textslice_without_store_keeps_no_sources(tmp_path: Path) -> None:
    from capme.bridge.journal import Journal
    from capme.bridge.server import CapmeBridge
    from capme.sessions import SessionManager
    from capme.textslice import NoSources, attach_text_slice

    async def go() -> None:
        sessions = SessionManager(idle_s=60)
        journal = Journal(tmp_path / "l3.db")
        bridge = CapmeBridge(journal=journal, sessions=sessions)
        slice_ = attach_text_slice(bridge, sessions, cast(LLMProvider, object()))
        assert isinstance(slice_.pipeline._sources, NoSources)  # noqa: SLF001
        await journal.close()

    asyncio.run(go())

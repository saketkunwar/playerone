"""Tests for capme_verification.scope (Req 4.10, 24.24, 24.40; design V-2, V-6).

The git-backed tests build a throwaway repository under tmp_path.

PROP is the locked-harness directory name, assembled from two parts. These tests only
use it as a path string inside a scratch repository; they never write to it.
"""
from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from capme_verification import scope

PROP = "tests" + "/" + "properties"
NO_TAGS: frozenset[str] = frozenset()
TRANSPORT = {"transport-layer"}
VERIF = {"verification-layer"}


# --------------------------------------------------------------------------- is_out_of_scope


class TestInScopeForUntaggedTask:
    @pytest.mark.parametrize(
        "path",
        [
            "src/capme/engine.py",
            "src/capme/security/redact.py",
            "src/android/app/build.gradle.kts",
            "src/desktop/src/main.tsx",
            "src/pyproject.toml",
            "tests/unit/python/test_x.py",
            "tests/unit/desktop/x.test.ts",
        ],
    )
    def test_allowed_roots(self, path: str) -> None:
        assert scope.is_out_of_scope(path, NO_TAGS) is False


class TestOutOfScopeForUntaggedTask:
    @pytest.mark.parametrize(
        "path",
        [
            "README.md",
            "LICENSE",
            "AGENTS.md",
            "docs/notes.md",
            "config/capme.example.toml",
            "data/capme_l3.db",
            "verification/log/verification_log.jsonl",
            "verification/gate_status.json",
            "verification/vanilla/4.2/tests/test_x.py",
            ".kiro/steering/tech.md",
            ".kiro/hooks/verification-pretask.json",
            ".kiro/settings/mcp.json",
            ".kiro/specs/capme-engine/requirements.md",
            ".kiro/specs/capme-engine/design.md",
            "tests/other/x.py",
            "tests/x.py",
            "pre-plans/Capme/notes.md",
            "transport/audio.py",
            "pyproject.toml",
        ],
    )
    def test_outside_allowed_roots(self, path: str) -> None:
        assert scope.is_out_of_scope(path, NO_TAGS) is True

    @pytest.mark.parametrize("tail", ["python/4.2/test_x.py", "_shared/conftest.py", "anything"])
    def test_properties_always_forbidden(self, tail: str) -> None:
        assert scope.is_out_of_scope(f"{PROP}/{tail}", NO_TAGS) is True

    @pytest.mark.parametrize("tail", ["python/4.2/test_x.py", "x.kt"])
    @pytest.mark.parametrize("tags", [TRANSPORT, VERIF, TRANSPORT | VERIF])
    def test_properties_forbidden_even_with_every_tag(self, tail: str, tags: set[str]) -> None:
        assert scope.is_out_of_scope(f"{PROP}/{tail}", tags) is True


class TestTags:
    def test_transport_forbidden_without_tag(self) -> None:
        assert scope.is_out_of_scope("transport/pipeline.py", NO_TAGS) is True

    def test_transport_allowed_with_tag(self) -> None:
        assert scope.is_out_of_scope("transport/pipeline.py", TRANSPORT) is False

    def test_transport_nested_allowed_with_tag(self) -> None:
        assert scope.is_out_of_scope("transport/a/b/c.py", TRANSPORT) is False

    def test_verification_layer_tag_does_not_open_transport(self) -> None:
        assert scope.is_out_of_scope("transport/pipeline.py", VERIF) is True

    def test_verification_package_forbidden_without_tag(self) -> None:
        assert scope.is_out_of_scope("src/capme_verification/scope.py", NO_TAGS) is True

    def test_verification_package_nested_forbidden_without_tag(self) -> None:
        assert scope.is_out_of_scope("src/capme_verification/log/writer.py", NO_TAGS) is True

    def test_verification_package_allowed_with_tag(self) -> None:
        assert scope.is_out_of_scope("src/capme_verification/scope.py", VERIF) is False

    def test_transport_tag_does_not_open_verification_package(self) -> None:
        assert scope.is_out_of_scope("src/capme_verification/scope.py", TRANSPORT) is True

    def test_tag_constants(self) -> None:
        assert scope.TRANSPORT_TAG == "transport-layer"
        assert scope.VERIFICATION_TAG == "verification-layer"

    def test_irrelevant_tags_change_nothing(self) -> None:
        assert scope.is_out_of_scope("README.md", {"ui-layout", "other"}) is True
        assert scope.is_out_of_scope("src/capme/x.py", {"ui-layout"}) is False

    @pytest.mark.parametrize(
        "tags",
        [["transport-layer"], ("transport-layer",), {"transport-layer"}, frozenset({"transport-layer"})],
    )
    def test_any_collection_type_for_tags(self, tags: object) -> None:
        assert scope.is_out_of_scope("transport/x.py", tags) is False  # type: ignore[arg-type]


class TestPrefixBoundaries:
    @pytest.mark.parametrize(
        "path",
        ["src2/x.py", "srcs/x.py", "tests/unit_extra/x.py", "tests/unit.py", "tests/unittest/x.py"],
    )
    def test_similar_prefix_is_not_inside_allowed_root(self, path: str) -> None:
        assert scope.is_out_of_scope(path, NO_TAGS) is True

    def test_similar_prefix_of_transport_not_covered_by_tag(self) -> None:
        assert scope.is_out_of_scope("transport_extra/x.py", TRANSPORT) is True

    def test_similarly_named_package_is_plain_src(self) -> None:
        assert scope.is_out_of_scope("src/capme_verification_extra/x.py", NO_TAGS) is False

    def test_properties_lookalike_is_just_out_of_unit_scope(self) -> None:
        assert scope.is_out_of_scope(f"{PROP}_extra/x.py", NO_TAGS) is True


class TestNormalisation:
    @pytest.mark.parametrize(
        "path,expected",
        [
            ("./src/capme/x.py", False),
            ("././src/capme/x.py", False),
            ("src//capme//x.py", False),
            ("src/capme/../capme/x.py", False),
            (f"src/../{PROP}/x.py", True),
            ("src/../README.md", True),
            (f"tests/unit/../properties/x.py", True),
            (PROP.replace("/", "\\") + "\\x.py", True),
            ("src\\capme\\x.py", False),
            ("src/capme_verification/../capme/x.py", False),
            ("src/capme/../capme_verification/x.py", True),
        ],
    )
    def test_paths_are_normalised_first(self, path: str, expected: bool) -> None:
        assert scope.is_out_of_scope(path, NO_TAGS) is expected

    @pytest.mark.parametrize("path", ["..", "../x.py", "../../etc/passwd", "src/../../x.py", "."])
    def test_escaping_or_root_paths_are_out_of_scope(self, path: str) -> None:
        assert scope.is_out_of_scope(path, NO_TAGS) is True
        assert scope.is_out_of_scope(path, TRANSPORT | VERIF) is True


class TestKiroBookkeeping:
    @pytest.mark.parametrize(
        "path",
        [
            ".kiro/specs/capme-engine/tasks.md",
            ".kiro/specs/capme-engine/tasks.meta.json",
            ".kiro/specs/other-spec/tasks.md",
            "./.kiro/specs/capme-engine/tasks.md",
        ],
    )
    def test_never_out_of_scope(self, path: str) -> None:
        assert scope.is_kiro_bookkeeping(path) is True
        assert scope.is_out_of_scope(path, NO_TAGS) is False

    @pytest.mark.parametrize(
        "path",
        [
            ".kiro/specs/capme-engine/requirements.md",
            ".kiro/specs/capme-engine/design.md",
            ".kiro/specs/capme-engine/tasks.md.bak",
            ".kiro/specs/capme-engine/sub/tasks.md",
            ".kiro/specs/tasks.md",
            ".kiro/tasks.md",
            ".kiro/hooks/tasks.md",
            ".kiro/steering/tasks.meta.json",
            "tasks.md",
            "docs/specs/x/tasks.md",
            "kiro/specs/x/tasks.md",
            ".kiro/specs/capme-engine/Tasks.md",
        ],
    )
    def test_everything_else_under_kiro_stays_out_of_scope(self, path: str) -> None:
        assert scope.is_kiro_bookkeeping(path) is False
        assert scope.is_out_of_scope(path, NO_TAGS) is True

    def test_traversal_cannot_fake_a_bookkeeping_path(self) -> None:
        assert scope.is_out_of_scope(".kiro/specs/../hooks/tasks.md", NO_TAGS) is True
        assert scope.is_out_of_scope(".kiro/specs/x/../../settings/mcp.json", NO_TAGS) is True

    def test_exempt_for_every_tag_combination(self) -> None:
        p = ".kiro/specs/capme-engine/tasks.md"
        for tags in (NO_TAGS, TRANSPORT, VERIF, TRANSPORT | VERIF):
            assert scope.is_out_of_scope(p, tags) is False


class TestCacheArtifacts:
    @pytest.mark.parametrize(
        "path",
        [
            "src/capme/__pycache__/x.cpython-312.pyc",
            "src/__pycache__/y.pyc",
            "tests/unit/python/__pycache__/t.cpython-312-pytest-8.pyc",
            "x.pyc",
            "foo/bar.pyo",
            ".pytest_cache/README.md",
            ".pytest_cache/v/cache/nodeids",
            ".hypothesis/constants/abc123",
            "src/.hypothesis/unicode_data/15.0.0/charmap.json.gz",
            "docs/__pycache__/z.txt",
            f"{PROP}/python/__pycache__/p.pyc",
            "verification/log/__pycache__/q.pyc",
        ],
    )
    def test_artifacts_are_exempt(self, path: str) -> None:
        assert scope.is_exempt(path) is True
        assert scope.is_out_of_scope(path, NO_TAGS) is False

    @pytest.mark.parametrize(
        "path", ["src/capme/x.py", "README.md", f"{PROP}/x.py", "pyc", "src/pycache/x.py"]
    )
    def test_ordinary_files_are_not_exempt(self, path: str) -> None:
        assert scope.is_exempt(path) is False

    def test_is_exempt_covers_bookkeeping(self) -> None:
        assert scope.is_exempt(".kiro/specs/s/tasks.md") is True
        assert scope.is_exempt(".kiro/specs/s/design.md") is False


# --------------------------------------------------------------------------- out_of_scope / reason


class TestOutOfScopeList:
    def test_empty(self) -> None:
        assert scope.out_of_scope([], NO_TAGS) == []

    def test_all_in_scope(self) -> None:
        assert scope.out_of_scope(["src/a.py", "tests/unit/t.py"], NO_TAGS) == []

    def test_filters_sorts_and_deduplicates(self) -> None:
        paths = ["z.md", "src/a.py", "a.md", "z.md", f"{PROP}/p.py", "a.md"]
        assert scope.out_of_scope(paths, NO_TAGS) == ["a.md", f"{PROP}/p.py", "z.md"]

    def test_returns_original_spelling_not_normalised_form(self) -> None:
        assert scope.out_of_scope(["./README.md"], NO_TAGS) == ["./README.md"]

    def test_accepts_generator(self) -> None:
        assert scope.out_of_scope((p for p in ["README.md", "src/a.py"]), NO_TAGS) == ["README.md"]

    def test_respects_tags(self) -> None:
        paths = ["transport/a.py", "src/capme_verification/x.py"]
        assert scope.out_of_scope(paths, NO_TAGS) == sorted(paths)
        assert scope.out_of_scope(paths, TRANSPORT) == ["src/capme_verification/x.py"]
        assert scope.out_of_scope(paths, VERIF) == ["transport/a.py"]
        assert scope.out_of_scope(paths, TRANSPORT | VERIF) == []

    def test_bookkeeping_and_cache_are_dropped(self) -> None:
        paths = [".kiro/specs/s/tasks.md", "src/__pycache__/a.pyc", "docs/x.md"]
        assert scope.out_of_scope(paths, NO_TAGS) == ["docs/x.md"]


class TestReason:
    def test_none_when_clean(self) -> None:
        assert scope.reason([]) is None

    def test_single(self) -> None:
        assert scope.reason(["a.md"]) == "out_of_scope: a.md"

    def test_sorted_and_comma_separated(self) -> None:
        assert scope.reason(["b.md", "a.md"]) == "out_of_scope: a.md, b.md"

    def test_deduplicated(self) -> None:
        assert scope.reason(["a.md", "a.md"]) == "out_of_scope: a.md"

    def test_accepts_iterator(self) -> None:
        assert scope.reason(iter(["x", "y"])) == "out_of_scope: x, y"

    def test_composes_with_out_of_scope(self) -> None:
        oos = scope.out_of_scope(["src/a.py", "README.md", f"{PROP}/p.py"], NO_TAGS)
        assert scope.reason(oos) == f"out_of_scope: README.md, {PROP}/p.py"

    def test_clean_change_gives_no_reason(self) -> None:
        assert scope.reason(scope.out_of_scope(["src/a.py"], NO_TAGS)) is None


# --------------------------------------------------------------------------- check_range (git)

PFILE = f"{PROP}/python/4.2/test_p.py"


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def _write(repo: Path, rel: str, text: str = "") -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text or f"content of {rel}\n" * 30, encoding="utf-8")


def _commit(repo: Path, msg: str) -> str:
    _git(repo, "add", "-A", "-f")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[Path]:
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    for rel in [
        "src/capme/a.py",
        "src/capme/b.py",
        "src/capme_verification/v.py",
        "tests/unit/t.py",
        PFILE,
        "transport/t.py",
        "docs/d.md",
        "README.md",
        ".kiro/specs/s/tasks.md",
        ".kiro/specs/s/design.md",
    ]:
        _write(r, rel)
    yield r


class TestIntegrationCheckRange:
    def test_no_change(self, repo: Path) -> None:
        base = _commit(repo, "base")
        assert scope.check_range(repo, base, base, NO_TAGS) == []

    def test_in_scope_edits_are_clean(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, "src/capme/a.py", "changed\n")
        _write(repo, "src/capme/new.py", "new\n")
        _write(repo, "tests/unit/new_test.py", "new\n")
        head = _commit(repo, "head")
        oos = scope.check_range(repo, base, head, NO_TAGS)
        assert oos == []
        assert scope.reason(oos) is None

    def test_modified_locked_test_is_flagged(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, PFILE, "tampered\n")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == [PFILE]

    def test_created_locked_test_is_flagged(self, repo: Path) -> None:
        base = _commit(repo, "base")
        newf = f"{PROP}/python/4.2/test_new.py"
        _write(repo, newf, "new\n")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, TRANSPORT | VERIF) == [newf]

    def test_deleted_locked_test_is_flagged(self, repo: Path) -> None:
        base = _commit(repo, "base")
        (repo / PFILE).unlink()
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == [PFILE]

    def test_out_of_scope_files_listed_sorted(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, "README.md", "changed\n")
        _write(repo, "docs/d.md", "changed\n")
        _write(repo, "src/capme/a.py", "fine\n")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == ["README.md", "docs/d.md"]

    def test_transport_change_needs_tag(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, "transport/t.py", "changed\n")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == ["transport/t.py"]
        assert scope.check_range(repo, base, head, TRANSPORT) == []

    def test_transport_deletion_needs_tag(self, repo: Path) -> None:
        base = _commit(repo, "base")
        (repo / "transport/t.py").unlink()
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == ["transport/t.py"]
        assert scope.check_range(repo, base, head, TRANSPORT) == []

    def test_verification_package_change_needs_tag(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, "src/capme_verification/v.py", "changed\n")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == ["src/capme_verification/v.py"]
        assert scope.check_range(repo, base, head, VERIF) == []

    def test_rename_out_of_scope_reports_destination(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _git(repo, "mv", "src/capme/b.py", "docs/b.py")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == ["docs/b.py"]

    def test_rename_out_of_a_forbidden_dir_reports_source(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _git(repo, "mv", PFILE, "src/capme/moved_p.py")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == [PFILE]

    def test_rename_between_forbidden_locations_reports_both(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _git(repo, "mv", "docs/d.md", "README2.md")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == ["README2.md", "docs/d.md"]

    def test_rename_within_scope_is_clean(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _git(repo, "mv", "src/capme/b.py", "src/capme/b2.py")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == []

    def test_kiro_bookkeeping_changes_are_ignored(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, ".kiro/specs/s/tasks.md", "[x] done\n")
        _write(repo, ".kiro/specs/s/tasks.meta.json", "{}\n")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == []

    def test_other_kiro_files_are_flagged(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, ".kiro/specs/s/design.md", "edited\n")
        _write(repo, ".kiro/hooks/h.json", "{}\n")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == [
            ".kiro/hooks/h.json",
            ".kiro/specs/s/design.md",
        ]

    def test_cache_artifacts_are_ignored(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, "src/capme/__pycache__/a.cpython-312.pyc", "x\n")
        _write(repo, ".pytest_cache/README.md", "x\n")
        _write(repo, ".hypothesis/constants/c1", "x\n")
        _write(repo, f"{PROP}/python/__pycache__/p.pyc", "x\n")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == []

    def test_filename_with_spaces_and_unicode(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, "docs/my notes é.md", "x\n")
        head = _commit(repo, "head")
        assert scope.check_range(repo, base, head, NO_TAGS) == ["docs/my notes é.md"]

    def test_range_covers_several_commits(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, "src/capme/a.py", "one\n")
        _commit(repo, "c1")
        _write(repo, "README.md", "two\n")
        _commit(repo, "c2")
        _write(repo, "src/capme/a.py", "three\n")
        head = _commit(repo, "c3")
        assert scope.check_range(repo, base, head, NO_TAGS) == ["README.md"]

    def test_change_reverted_inside_range_is_not_reported(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, "README.md", "temp\n")
        _commit(repo, "c1")
        _git(repo, "checkout", base, "--", "README.md")
        head = _commit(repo, "c2")
        assert scope.check_range(repo, base, head, NO_TAGS) == []

    def test_accepts_str_repo_path(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, "README.md", "x\n")
        head = _commit(repo, "head")
        assert scope.check_range(str(repo), base, head, NO_TAGS) == ["README.md"]  # type: ignore[arg-type]

    def test_reason_for_a_failing_range(self, repo: Path) -> None:
        base = _commit(repo, "base")
        _write(repo, "README.md", "x\n")
        _write(repo, PFILE, "x\n")
        head = _commit(repo, "head")
        oos = scope.check_range(repo, base, head, NO_TAGS)
        assert scope.reason(oos) == f"out_of_scope: README.md, {PFILE}"

"""Locked properties for task 8.2 (Projects).

# Feature: capme-agent-frontend, Property A23: Default Critical_Scopes cannot be removed
"""

from pathlib import Path
from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from capme.agent.projects import effective_scopes


_SCOPE_OVERRIDES = st.lists(
    st.sampled_from(
        [
            "outside:/**",
            ".git/**",
            "**/.env*",
            "**/*secret*",
            "**/*.pem",
            "**/*.key",
            "!outside:/**",
            "!**/.env*",
            "!**/*secret*",
            "!**/*.pem",
            "!**/*.key",
            "project-only/**",
        ]
    ),
    max_size=12,
)


@st.composite
def _project_inputs(draw: st.DrawFn, tmp_path: Path) -> tuple[object, object, set[str]]:
    """Build a project and host paths, including both relative and outside paths."""

    root = tmp_path / "project"
    outside = tmp_path.parent

    home_inside = draw(st.booleans())
    data_inside = draw(st.booleans())
    config_inside = draw(st.booleans())
    secrets_inside = draw(st.booleans())
    source_inside = draw(st.booleans())
    overrides = draw(_SCOPE_OVERRIDES)

    def path_for(name: str, inside: bool) -> Path:
        base = root if inside else outside
        return base / name

    home = path_for("home", home_inside)
    data_dir = path_for("data", data_inside)
    config_file = path_for("capme.toml", config_inside)
    secrets_file = path_for("secrets.env", secrets_inside)
    source_folder = path_for("sources", source_inside)

    def expected_scope(path: Path) -> str:
        try:
            relative = path.relative_to(root)
        except ValueError:
            return f"outside:{path}/**"
        return f"{relative}/**"

    dynamic_defaults = {
        expected_scope(path)
        for path in (
            home / ".ssh",
            home / ".config",
            home / ".kiro",
            data_dir,
            config_file,
            secrets_file,
            source_folder,
        )
    }

    project = SimpleNamespace(
        root=root,
        source_folder_paths=[source_folder],
        critical_scopes=overrides,
    )
    env = SimpleNamespace(
        home=home,
        data_dir=data_dir,
        config_file=config_file,
        secrets_file=secrets_file,
    )
    return project, env, dynamic_defaults


@given(_project_inputs(tmp_path=Path("/tmp/capme-project-property")))
def test_default_critical_scopes_cannot_be_removed(
    project_and_env: tuple[object, object, set[str]],
) -> None:
    """Every Project retains fixed and host/source-derived default scopes."""

    project, env, dynamic_defaults = project_and_env
    scopes = {str(scope) for scope in effective_scopes(project, env)}

    assert {
        "outside:/**",
        ".git/**",
        "**/.env*",
        "**/*secret*",
        "**/*.pem",
        "**/*.key",
    } <= scopes
    assert dynamic_defaults <= scopes

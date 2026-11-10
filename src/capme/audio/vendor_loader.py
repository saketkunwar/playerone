"""Vendor loader shim (design D-11; task 18.1; Req 4.4, 4.10).

The vendored audio transport (``transport/audio/python``) was written as the package
``voice_bridge`` and imports its siblings with relative imports (``..bridge.speech``,
``..config``). Its files must stay unmodified (Req 4.10), so this module registers the package
layout in ``sys.modules`` instead:

* ``voice_bridge`` and ``voice_bridge.bridge``: empty packages;
* ``voice_bridge.bridge.speech``: ``transport/audio/python/speech.py`` loaded from its file;
* ``voice_bridge.voice``: a package whose ``__path__`` is ``transport/audio/python/voice``;
* ``voice_bridge.config``: exposes ``Config``, an alias for ``CapmeVoiceConfig``.

``voice_bridge.voice.pipeline`` is not imported here; it needs optional audio dependencies.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from capme.audio.voice_config import CapmeVoiceConfig

PACKAGE = "voice_bridge"
_MARKER = "_capme_vendor_loaded"
_NAMES = (
    PACKAGE,
    f"{PACKAGE}.bridge",
    f"{PACKAGE}.bridge.speech",
    f"{PACKAGE}.voice",
    f"{PACKAGE}.config",
)

# src/capme/audio/vendor_loader.py -> repository root
DEFAULT_TRANSPORT_DIR = Path(__file__).resolve().parents[3] / "transport" / "audio" / "python"


class VendorLoadError(Exception):
    """The vendored transport cannot be registered. The message names the condition."""


def _package(name: str, path: list[str]) -> ModuleType:
    module = ModuleType(name)
    module.__path__ = path
    module.__package__ = name
    return module


def is_loaded() -> bool:
    return getattr(sys.modules.get(PACKAGE), _MARKER, False) is True


def load_voice_bridge(transport_dir: str | Path | None = None) -> ModuleType:
    """Register ``voice_bridge`` and return it. Calling it again is a no-op.

    Raises ``VendorLoadError`` when the vendored files are missing or when a different
    ``voice_bridge`` is already imported (it is never replaced).
    """
    existing = sys.modules.get(PACKAGE)
    if existing is not None:
        if getattr(existing, _MARKER, False) is True:
            return existing
        raise VendorLoadError("a different 'voice_bridge' package is already imported")

    root = Path(transport_dir) if transport_dir is not None else DEFAULT_TRANSPORT_DIR
    speech_file = root / "speech.py"
    voice_dir = root / "voice"
    if not speech_file.is_file():
        raise VendorLoadError(f"vendored speech module not found: {speech_file}")
    if not voice_dir.is_dir():
        raise VendorLoadError(f"vendored voice package not found: {voice_dir}")

    pkg = _package(PACKAGE, [])
    bridge_pkg = _package(f"{PACKAGE}.bridge", [])
    voice_pkg = _package(f"{PACKAGE}.voice", [str(voice_dir)])
    config_mod = ModuleType(f"{PACKAGE}.config")
    config_mod.Config = CapmeVoiceConfig  # type: ignore[attr-defined]

    speech_name = f"{PACKAGE}.bridge.speech"
    spec = importlib.util.spec_from_file_location(speech_name, speech_file)
    if spec is None or spec.loader is None:
        raise VendorLoadError(f"cannot load {speech_file}")
    speech = importlib.util.module_from_spec(spec)

    pkg.bridge = bridge_pkg  # type: ignore[attr-defined]
    pkg.voice = voice_pkg  # type: ignore[attr-defined]
    pkg.config = config_mod  # type: ignore[attr-defined]
    bridge_pkg.speech = speech  # type: ignore[attr-defined]
    setattr(pkg, _MARKER, True)

    registered = {
        PACKAGE: pkg,
        f"{PACKAGE}.bridge": bridge_pkg,
        f"{PACKAGE}.voice": voice_pkg,
        f"{PACKAGE}.config": config_mod,
        speech_name: speech,  # before exec: its dataclasses look the module up by name
    }
    sys.modules.update(registered)
    try:
        spec.loader.exec_module(speech)
    except BaseException:
        unload_voice_bridge()
        raise
    return pkg


def unload_voice_bridge() -> None:
    """Remove every ``voice_bridge*`` entry from ``sys.modules`` (tests, reload)."""
    for name in [n for n in sys.modules if n == PACKAGE or n.startswith(f"{PACKAGE}.")]:
        del sys.modules[name]


def import_vendored(name: str) -> ModuleType:
    """Import ``voice_bridge.<name>`` (for example ``bridge.speech``, ``voice.gateway``)."""
    load_voice_bridge()
    return importlib.import_module(f"{PACKAGE}.{name}")

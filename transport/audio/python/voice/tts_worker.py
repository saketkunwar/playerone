"""Isolated Kokoro worker: synthesis runs in a dedicated process that does nothing
else (same configuration as the always-working standalone path).

Rationale: in-process synthesis hangs intermittently inside live calls (starts,
then never returns, no error) while the identical call works in a clean
process. A worker with a timeout keeps one stuck utterance from wedging the
call: on timeout the worker is killed, respawned, and the utterance skipped.
"""
from __future__ import annotations

import logging
import multiprocessing as mp
import time
from typing import Optional

log = logging.getLogger("voice_bridge.tts_worker")

_REQUEST_TIMEOUT_S = 30.0


def _worker_main(conn, model_path: str, voices_path: str, voice: str) -> None:
    try:
        from kokoro_onnx import Kokoro
        import numpy as np
        engine = Kokoro(model_path, voices_path)
        conn.send(("ready", ""))
        while True:
            text = conn.recv()
            if text is None:
                return
            try:
                samples, _ = engine.create(text, voice=voice, lang="en-us")
                conn.send(("ok", (np.asarray(samples, dtype=np.float32) * 32767).astype("<i2").tobytes()))
            except Exception as e:
                conn.send(("error", f"{e}"))
    except Exception as e:
        try:
            conn.send(("error", f"worker init failed: {e}"))
        except Exception:
            pass


class TtsWorker:
    def __init__(self, model_path: str, voices_path: str, voice: str):
        self._args = (model_path, voices_path, voice)
        self._proc: Optional[mp.Process] = None
        self._conn = None
        self._spawn()

    def _spawn(self) -> None:
        self._close()
        ctx = mp.get_context("spawn")
        parent, child = ctx.Pipe(duplex=True)
        self._proc = ctx.Process(target=_worker_main, args=(child, *self._args), daemon=True)
        self._proc.start()
        child.close()
        self._conn = parent
        try:
            if self._conn.poll(120):
                status, msg = self._conn.recv()
                if status != "ready":
                    log.warning("tts worker failed to start: %s", msg)
            else:
                log.warning("tts worker start timed out; respawning on demand")
        except Exception as e:
            log.warning("tts worker handshake failed: %s", e)

    def _close(self) -> None:
        try:
            if self._conn is not None:
                try:
                    self._conn.send(None)
                except Exception:
                    pass
                self._conn.close()
        except Exception:
            pass
        self._conn = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.join(timeout=5)
                if self._proc.is_alive():
                    self._proc.kill()
            except Exception:
                pass
        self._proc = None

    def synthesize(self, text: str) -> bytes:
        """Blocking render with timeout+respawn. Never raises; b"" means skipped."""
        for attempt in (0, 1):
            try:
                if self._conn is None or not (self._proc and self._proc.is_alive()):
                    self._spawn()
                assert self._conn is not None
                self._conn.send(text)
                if not self._conn.poll(_REQUEST_TIMEOUT_S):
                    raise TimeoutError("tts worker timed out")
                status, payload = self._conn.recv()
                if status == "ok":
                    return payload
                log.warning("tts worker error: %s", payload)
                return b""
            except Exception as e:
                log.warning("tts synthesize failed (attempt %d): %s", attempt, e)
                self._spawn()
                time.sleep(0.2)
        return b""

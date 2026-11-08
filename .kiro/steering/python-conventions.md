---
inclusion: fileMatch
fileMatchPattern: "src/**/*.py"
---

# Python conventions

Source: design.md (Technology Stack, Data Models, Pre_Fix_Snapshot detection). Only rules stated there are listed. No other style rules are implied.

- Python 3.12, asyncio, FastAPI, uvicorn.
- Schemas are pydantic v2 models. Every model uses `extra="forbid"` unless noted (design, Data Models).
- Learning, feedback, preference and HITL code receive CSPs as frozen pydantic models (`ConfigDict(frozen=True)`) (design, Conflict preservation).
- Only `epistemic/conflicts.py` may assign or clear CONFLICT_DETECTED (design, Conflict preservation).
- Durable state uses SQLite in WAL mode through `aiosqlite`.
- HTTP clients use `httpx.AsyncClient` (Jev_Classifier).
- The code must pass `mypy --strict src/capme src/capme_verification`.

"""Approving a draft: save exactly what the owner was shown, and log the decision."""

from __future__ import annotations

from ..profiles import ProfileError, ProfileInfo, registry
from ..storage import RunStore, StoredDraft
from . import draft as drafting
from .. import eventlog


async def approve_draft(store: RunStore, user_id: str, draft: StoredDraft) -> ProfileInfo:
    """Rebuild the profile from the logged diff, check it against the hashes, save it, log the decision.

    Raises ``ProfileError`` and saves nothing when the diff no longer matches its hash, or when the profile the
    draft was based on has changed since.
    """
    if drafting.diff_hash(draft.diff) != draft.diff_sha256:
        raise ProfileError("the logged diff does not match its hash")
    profile = drafting.apply_diff(registry.get(draft.base_id), draft.new_id, draft.diff)
    if profile.content_hash() != draft.profile_sha256:
        raise ProfileError("the profile it was based on has changed since the draft was made")
    info = registry.save(profile)
    await store.add_event(eventlog.PROFILE_SAVED, user_id, info.id, info.id,
                          {"id": info.id, "version": info.version, "content_hash": info.content_hash, "from_draft": draft.seq})
    await store.decide_draft(user_id, draft, "approved", {"version": info.version, "content_hash": info.content_hash})
    return info

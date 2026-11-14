"""The driver's one conversation: an ordinary chat thread in the driver backend's own store.
It belongs to no project, so it is found by being the newest thread of the driver's
workspace, not by a fixed id; a reset starts a new one and keeps the old as a record."""
from __future__ import annotations

from agentd.chat.storage import ChatThreadStore

DRIVER_THREAD_TITLE = "God mode"


def driver_thread_id(store: ChatThreadStore, workspace: str) -> str:
    """The current driver conversation, created on first use."""
    threads = store.list_threads(workspace, light=True)
    if threads:
        return max(threads, key=lambda thread: thread.created_at).thread_id
    return reset_driver_thread(store, workspace)


def reset_driver_thread(store: ChatThreadStore, workspace: str) -> str:
    """A fresh conversation: nothing read in the old one is in its context."""
    return store.create_thread(workspace, DRIVER_THREAD_TITLE).thread_id

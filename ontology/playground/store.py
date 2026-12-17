# SPDX-License-Identifier: MIT
"""Playground tables: element index and conversations.

Shares :class:`ontology.store.db.Store`'s connection helper, like ``AlignmentStore``.
Schema v8: every row belongs to a project; ``scope`` is a key inside the project (the
ontology name today). A :class:`PlaygroundStore` reads and writes one project. Schema v14:
a conversation has an owner and a visibility, and a message the way it was asked."""

from __future__ import annotations

import json
import uuid
from array import array
from dataclasses import dataclass
from typing import Any

from ontology.store.backend import insert_returning_id
from ontology.store.db import Store, now_iso

#: newest conversations kept per owner in a project (older ones pruned on insert)
MAX_CONVERSATIONS = 200
VISIBILITIES = ("private", "project")
MODES = ("chat", "sql", "sparql")
#: largest recorded result of a data question or a query, as JSON text
MAX_PAYLOAD_CHARS = 262_144


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def pack(vector: list[float]) -> bytes:
    return array("f", vector).tobytes()


def unpack(blob: bytes | None) -> list[float] | None:
    if not blob:
        return None
    out = array("f")
    out.frombytes(blob)
    return out.tolist()


@dataclass
class IndexRow:
    element_id: str
    element_type: str
    text_sha: str
    embedding: list[float] | None
    model: str


def _plain(row: Any) -> dict[str, Any]:
    """A row as a dict without the Postgres-only ``rowid`` tie-break column."""
    return {k: row[k] for k in row.keys() if k != "rowid"}


class PlaygroundStore:
    """The playground tables of one project (*project_id* None = the default project;
    deprecated, prefer ``store.project(...).playground()``)."""

    def __init__(self, store: Store, project_id: str | None = None) -> None:
        self.store = store
        self.project_id = project_id or store.default_project_id
        #: who starts the conversations this store creates: ``(user id, display name)``;
        #: ``(None, "")`` without accounts (such a conversation belongs to the project)
        self.owner: tuple[str | None, str] = (None, "")

    def _conn(self):
        return self.store._conn()

    # --- element index ------------------------------------------------------------------

    def index_meta(self, scope: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM playground_index_meta WHERE project_id = ? AND scope = ?",
                (self.project_id, scope),
            ).fetchone()
        return dict(row) if row else None

    def index_rows(self, scope: str) -> dict[str, IndexRow]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM playground_index WHERE project_id = ? AND scope = ?",
                (self.project_id, scope),
            ).fetchall()
        return {
            r["element_id"]: IndexRow(
                r["element_id"],
                r["element_type"],
                r["text_sha"],
                unpack(r["embedding"]),
                r["model"],
            )
            for r in rows
        }

    def replace_index(self, scope: str, rows: list[IndexRow], *, revision: int, model: str) -> None:
        """The index of *scope* becomes exactly *rows* (one transaction)."""
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM playground_index WHERE project_id = ? AND scope = ?",
                (self.project_id, scope),
            )
            conn.executemany(
                "INSERT INTO playground_index (project_id, scope, element_id, element_type, "
                "text_sha, embedding, model) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        self.project_id,
                        scope,
                        r.element_id,
                        r.element_type,
                        r.text_sha,
                        pack(r.embedding) if r.embedding else None,
                        r.model,
                    )
                    for r in rows
                ],
            )
            conn.execute(
                "INSERT INTO playground_index_meta (project_id, scope, revision, "
                "model, elements, built_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (project_id, scope) DO UPDATE SET revision = excluded.revision, "
                "model = excluded.model, elements = excluded.elements, "
                "built_at = excluded.built_at",
                (self.project_id, scope, revision, model, len(rows), now_iso()),
            )

    def adopt_scope(self, key: str) -> int:
        """Make *key* the project's only scope (the playground keys its scope by the
        project id; earlier rows carry the ontology's name, which a project rename
        changes): every conversation of the project moves to *key*; the element index of
        the most recently built other scope moves too when *key* has none, the rest of the
        index is dropped (a cache, rebuilt on demand). One transaction; returns how many
        conversations moved."""
        with self.store._immediate() as conn:
            moved = conn.execute(
                "UPDATE playground_conversations SET scope = ? WHERE project_id = ? AND scope != ?",
                (key, self.project_id, key),
            ).rowcount
            has_index = conn.execute(
                "SELECT 1 FROM playground_index_meta WHERE project_id = ? AND scope = ?",
                (self.project_id, key),
            ).fetchone()
            if not has_index:
                latest = conn.execute(
                    "SELECT scope FROM playground_index_meta WHERE project_id = ? AND scope != ? "
                    "ORDER BY built_at DESC LIMIT 1",
                    (self.project_id, key),
                ).fetchone()
                if latest is not None:
                    conn.execute(
                        "DELETE FROM playground_index WHERE project_id = ? AND scope = ?",
                        (self.project_id, key),
                    )
                    for table in ("playground_index", "playground_index_meta"):
                        conn.execute(
                            f"UPDATE {table} SET scope = ? WHERE project_id = ? AND scope = ?",
                            (key, self.project_id, latest[0]),
                        )
            for table in ("playground_index", "playground_index_meta"):
                conn.execute(
                    f"DELETE FROM {table} WHERE project_id = ? AND scope != ?",
                    (self.project_id, key),
                )
        return moved

    # --- conversations ------------------------------------------------------------------

    def create_conversation(self, scope: str, title: str) -> str:
        """A new conversation of :attr:`owner`: private to them, or the project's when
        there is no owner (accounts off). The owner's oldest ones beyond
        :data:`MAX_CONVERSATIONS` are pruned."""
        cid = uuid.uuid4().hex
        stamp = now_iso()
        owner_id, owner_name = self.owner
        visibility = "private" if owner_id else "project"
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO playground_conversations (id, project_id, scope, title, "
                "created_at, updated_at, owner_id, owner_name, visibility) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    cid,
                    self.project_id,
                    scope,
                    title[:200],
                    stamp,
                    stamp,
                    owner_id,
                    owner_name,
                    visibility,
                ),
            )
            conn.execute(
                "DELETE FROM playground_conversations WHERE project_id = ? AND scope = ? "
                "AND (owner_id = ? OR (owner_id IS NULL AND CAST(? AS TEXT) IS NULL)) "
                "AND id NOT IN (SELECT id FROM playground_conversations "
                "WHERE project_id = ? AND scope = ? "
                "AND (owner_id = ? OR (owner_id IS NULL AND CAST(? AS TEXT) IS NULL)) "
                "ORDER BY updated_at DESC, rowid DESC LIMIT ?)",
                (
                    self.project_id,
                    scope,
                    owner_id,
                    owner_id,
                    self.project_id,
                    scope,
                    owner_id,
                    owner_id,
                    MAX_CONVERSATIONS,
                ),
            )
        return cid

    def update_conversation(
        self, conversation_id: str, *, title: str | None = None, visibility: str | None = None
    ) -> bool:
        """Rename a conversation and/or change who may read it; False when it is unknown."""
        sets, args = [], []
        if title is not None:
            sets.append("title = ?")
            args.append(title[:200])
        if visibility is not None:
            if visibility not in VISIBILITIES:
                raise ValueError(f"visibility must be one of {VISIBILITIES}")
            sets.append("visibility = ?")
            args.append(visibility)
        if not sets:
            return self.get_conversation(conversation_id) is not None
        with self._conn() as conn:
            return (
                conn.execute(
                    f"UPDATE playground_conversations SET {', '.join(sets)} "  # noqa: S608
                    "WHERE id = ? AND project_id = ?",
                    (*args, conversation_id, self.project_id),
                ).rowcount
                > 0
            )

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._conn() as conn:
            return (
                conn.execute(
                    "DELETE FROM playground_conversations WHERE id = ? AND project_id = ?",
                    (conversation_id, self.project_id),
                ).rowcount
                > 0
            )

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM playground_conversations WHERE id = ? AND project_id = ?",
                (conversation_id, self.project_id),
            ).fetchone()
        return _plain(row) if row else None

    def list_conversations(
        self, scope: str, limit: int = MAX_CONVERSATIONS, *, viewer: str | None = None
    ) -> list[dict[str, Any]]:
        """Newest first. *viewer*: a user id -- their own conversations, the ones shared
        with the project and the ones without an owner; None (accounts off, the CLI): all."""
        where, args = "", [self.project_id, scope]
        if viewer is not None:
            where = "AND (c.owner_id IS NULL OR c.owner_id = ? OR c.visibility = 'project') "
            args.append(viewer)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT c.*, (SELECT count(*) FROM playground_messages m WHERE "
                "m.conversation_id = c.id) AS messages "
                "FROM playground_conversations c "
                f"WHERE c.project_id = ? AND c.scope = ? {where}"  # noqa: S608
                "ORDER BY c.updated_at DESC, c.rowid DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
            modes: dict[str, set[str]] = {}
            if rows:
                marks = ", ".join("?" * len(rows))
                for conv_id, mode in conn.execute(
                    "SELECT DISTINCT conversation_id, mode FROM playground_messages "
                    f"WHERE conversation_id IN ({marks})",  # noqa: S608
                    [r["id"] for r in rows],
                ).fetchall():
                    if mode:
                        modes.setdefault(conv_id, set()).add(mode)
        return [{**_plain(r), "modes": sorted(modes.get(r["id"], ()))} for r in rows]

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        *,
        retrieved: list[str] | None = None,
        citations: dict[str, Any] | None = None,
        provider: str = "",
        model: str = "",
        incomplete: bool = False,
        mode: str = "chat",
        payload: dict[str, Any] | None = None,
    ) -> int:
        stamp = now_iso()
        with self._conn() as conn:
            if not conn.execute(
                "SELECT 1 FROM playground_conversations WHERE id = ? AND project_id = ?",
                (conversation_id, self.project_id),
            ).fetchone():
                raise KeyError(f"no conversation {conversation_id!r} in this project")
            new_id = insert_returning_id(
                conn,
                "INSERT INTO playground_messages (conversation_id, role, content, "
                "retrieved_json, citations_json, provider, model, incomplete, created_at, "
                "mode, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    conversation_id,
                    role,
                    content,
                    _dumps(retrieved or []),
                    _dumps(citations or {}),
                    provider,
                    model,
                    int(incomplete),
                    stamp,
                    mode,
                    _dumps(payload or {}),
                ),
            )
            conn.execute(
                "UPDATE playground_conversations SET updated_at = ? WHERE id = ?",
                (stamp, conversation_id),
            )
            return int(new_id)

    def messages(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT m.* FROM playground_messages m JOIN playground_conversations c "
                "ON c.id = m.conversation_id WHERE m.conversation_id = ? AND c.project_id = ? "
                "ORDER BY m.id",
                (conversation_id, self.project_id),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "role": r["role"],
                "content": r["content"],
                "retrieved": json.loads(r["retrieved_json"]),
                "citations": json.loads(r["citations_json"]),
                "provider": r["provider"],
                "model": r["model"],
                "incomplete": bool(r["incomplete"]),
                "created_at": r["created_at"],
                "mode": r["mode"],
                "payload": json.loads(r["payload_json"] or "{}"),
            }
            for r in rows
        ]

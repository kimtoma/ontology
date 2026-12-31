# SPDX-License-Identifier: MIT
"""SQLite job/source store at ``<home>/ontology.db`` (stdlib ``sqlite3``, WAL mode).

The schema is a list of numbered migrations applied in order and recorded in
``schema_version`` (v1 is the whole initial schema). Later changes append to
:data:`MIGRATIONS`; never edit a migration that has shipped.
"""

from __future__ import annotations

import contextlib
import functools
import inspect
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from ontology import grades
from ontology.store.backend import (  # noqa: F401  (re-exported: tests import StoreLocked from here)
    BUSY_TIMEOUT_MS,
    PROCESS_OWNER,
    Backend,
    DatabaseError,
    IntegrityError,
    MissingObject,
    OperationalError,
    PostgresBackend,
    SqliteBackend,
    StoreLocked,
    _ensure_wal,
    _retry_locked,
    _SessionState,
    backend_for,
    is_unique_violation,
    store_lock_timeout_s,
)
from ontology.store.shared import (
    DB_NOW_ISO,
    HEARTBEAT_MAX_FAILURES,
    RunFenced,
    SharedState,
)

if TYPE_CHECKING:
    from ontology.config import Settings
    from ontology.playground.store import PlaygroundStore
    from ontology.store.agent_proposals import AgentProposals
    from ontology.store.agent_tokens import AgentTokens
    from ontology.store.confirmations import Confirmations
    from ontology.store.decisions import DecisionStore
    from ontology.store.evaluation import EvalStore

logger = logging.getLogger("ontology.store")

SourceKind = Literal["files", "database", "documents"]
RunStatus = Literal["pending", "queued", "running", "succeeded", "failed", "cancelled"]
#: Step statuses are free text in the schema; these are the ones Ontology writes.
StepStatus = Literal["pending", "running", "succeeded", "failed", "skipped"]
#: ``queued``: waiting for a worker (``ONTOLOGY_RUN_MODE=queue``); it keeps its project busy.
ACTIVE_RUN_STATUSES: tuple[str, ...] = ("pending", "queued", "running")

#: A migration is SQL (statements separated by ``;``) or a function run on the migrating
#: connection inside the migration's transaction (``PRAGMA foreign_keys`` is OFF there).
Migration = str | Callable[[sqlite3.Connection], None]

MIGRATIONS: list[tuple[int, Migration]] = [
    (
        1,
        # Schema v1. sources/runs/steps: registered sources and their runs. documents ..
        # evidence: the documents pipeline. term_embeddings/alignments/alignment_previews:
        # alignment of document concepts to upstream Terms (previews = `--dry-run`
        # verdicts, never accepted; proposal_json keeps a `same` verdict the identity
        # policy refused, for review). source_leases: cross-process reservation of a source
        # name. file_manifests: the input -> table manifest of the last load.
        # ontology_revision: bumped whenever a run finishes or a source is removed (cache
        # key of derived views; replaced by snapshots in v2). semantic_baselines: the catalog schema the semantic layer
        # was compiled from plus a pending invalidation. playground_*: the element index,
        # conversations and messages (incomplete = the stream ended without [DONE]).
        # term_alias_additions: synonyms Ontology wrote to upstream Terms;
        # term_refresh_pending: Terms whose embedding refresh is still owed.
        """
        CREATE TABLE IF NOT EXISTS sources (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL CHECK (kind IN ('files', 'database', 'documents')),
            locator TEXT NOT NULL,
            pg_database TEXT,
            catalog_database_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            source_id TEXT,
            status TEXT NOT NULL
                CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'cancelled')),
            started_at TEXT,
            finished_at TEXT,
            error TEXT,
            params_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS runs_source_idx ON runs (source_id, started_at);
        CREATE TABLE IF NOT EXISTS steps (
            id INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL,
            name TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            detail_json TEXT NOT NULL DEFAULT '{}',
            UNIQUE (run_id, name)
        );
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
            path TEXT NOT NULL,
            title TEXT NOT NULL,
            mime TEXT NOT NULL,
            engine TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            bytes INTEGER NOT NULL,
            pages INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (source_id, sha256)
        );
        CREATE INDEX IF NOT EXISTS documents_path_idx ON documents (source_id, path);
        CREATE TABLE IF NOT EXISTS chunks (
            id TEXT PRIMARY KEY,
            doc_id TEXT NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
            idx INTEGER NOT NULL,
            section_path TEXT NOT NULL DEFAULT '',
            page INTEGER,
            kind TEXT NOT NULL DEFAULT 'text',
            text TEXT NOT NULL,
            tokens INTEGER NOT NULL DEFAULT 0,
            extraction_json TEXT,
            extract_detail_json TEXT,
            extracted_at TEXT,
            UNIQUE (doc_id, idx)
        );
        CREATE TABLE IF NOT EXISTS concepts (
            id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            name_en TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL,
            definition TEXT NOT NULL DEFAULT '',
            synonyms_json TEXT NOT NULL DEFAULT '[]',
            attributes_json TEXT NOT NULL DEFAULT '[]',
            merged_from_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            UNIQUE (source_id, name)
        );
        CREATE TABLE IF NOT EXISTS relations (
            id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
            subject_concept_id TEXT NOT NULL REFERENCES concepts (id) ON DELETE CASCADE,
            predicate TEXT NOT NULL,
            object_concept_id TEXT NOT NULL REFERENCES concepts (id) ON DELETE CASCADE,
            label TEXT NOT NULL DEFAULT '',
            UNIQUE (source_id, subject_concept_id, predicate, object_concept_id)
        );
        CREATE TABLE IF NOT EXISTS evidence (
            id INTEGER PRIMARY KEY,
            concept_id TEXT REFERENCES concepts (id) ON DELETE CASCADE,
            relation_id TEXT REFERENCES relations (id) ON DELETE CASCADE,
            chunk_id TEXT NOT NULL REFERENCES chunks (id) ON DELETE CASCADE,
            quote TEXT NOT NULL,
            verified INTEGER NOT NULL CHECK (verified IN (0, 1)),
            CHECK ((concept_id IS NULL) <> (relation_id IS NULL))
        );
        CREATE INDEX IF NOT EXISTS evidence_concept_idx ON evidence (concept_id);
        CREATE INDEX IF NOT EXISTS evidence_relation_idx ON evidence (relation_id);
        CREATE TABLE IF NOT EXISTS term_embeddings (
            term_id TEXT NOT NULL,
            text_sha256 TEXT NOT NULL,
            model TEXT NOT NULL,
            dim INTEGER NOT NULL,
            vector_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (term_id, text_sha256, model)
        );
        CREATE TABLE IF NOT EXISTS alignments (
            id INTEGER PRIMARY KEY,
            source_id TEXT NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
            concept_id TEXT NOT NULL REFERENCES concepts (id) ON DELETE CASCADE,
            concept_name TEXT NOT NULL,
            structured_source TEXT NOT NULL DEFAULT '',
            term_id TEXT NOT NULL DEFAULT '',
            term_name TEXT NOT NULL DEFAULT '',
            relation TEXT NOT NULL CHECK (relation IN
                ('same', 'broader', 'narrower', 'related', 'none', 'skipped')),
            similarity REAL,
            confidence REAL,
            rationale TEXT NOT NULL DEFAULT '',
            accepted INTEGER NOT NULL DEFAULT 0 CHECK (accepted IN (0, 1)),
            judge_key TEXT NOT NULL DEFAULT '',
            candidates_json TEXT NOT NULL DEFAULT '[]',
            applied_json TEXT NOT NULL DEFAULT '{}',
            run_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            dry_run INTEGER NOT NULL DEFAULT 0 CHECK (dry_run IN (0, 1)),
            proposal_json TEXT NOT NULL DEFAULT '{}',
            UNIQUE (concept_id, term_id)
        );
        CREATE INDEX IF NOT EXISTS alignments_source_idx ON alignments (source_id);
        CREATE TABLE IF NOT EXISTS source_leases (
            source_name TEXT PRIMARY KEY,
            token TEXT NOT NULL,
            operation TEXT NOT NULL,
            pid INTEGER NOT NULL,
            acquired_at TEXT NOT NULL,
            expires_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS file_manifests (
            source_id TEXT PRIMARY KEY REFERENCES sources (id) ON DELETE CASCADE,
            manifest_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS alignment_previews (
            id INTEGER PRIMARY KEY,
            source_id TEXT NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
            concept_id TEXT NOT NULL REFERENCES concepts (id) ON DELETE CASCADE,
            concept_name TEXT NOT NULL,
            structured_source TEXT NOT NULL DEFAULT '',
            term_id TEXT NOT NULL DEFAULT '',
            term_name TEXT NOT NULL DEFAULT '',
            relation TEXT NOT NULL CHECK (relation IN
                ('same', 'broader', 'narrower', 'related', 'none', 'skipped')),
            similarity REAL,
            confidence REAL,
            rationale TEXT NOT NULL DEFAULT '',
            accepted INTEGER NOT NULL DEFAULT 0 CHECK (accepted = 0),
            dry_run INTEGER NOT NULL DEFAULT 1 CHECK (dry_run = 1),
            judge_key TEXT NOT NULL DEFAULT '',
            candidates_json TEXT NOT NULL DEFAULT '[]',
            applied_json TEXT NOT NULL DEFAULT '{}',
            run_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            proposal_json TEXT NOT NULL DEFAULT '{}',
            UNIQUE (concept_id)
        );
        CREATE INDEX IF NOT EXISTS alignment_previews_source_idx
            ON alignment_previews (source_id);
        CREATE TABLE IF NOT EXISTS ontology_revision (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            value INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO ontology_revision (id, value) VALUES (1, 0);
        CREATE TABLE IF NOT EXISTS semantic_baselines (
            source_id TEXT PRIMARY KEY REFERENCES sources (id) ON DELETE CASCADE,
            baseline_json TEXT,
            pending_json TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS playground_index (
            source_id TEXT NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
            element_id TEXT NOT NULL,
            element_type TEXT NOT NULL,
            text_sha TEXT NOT NULL,
            embedding BLOB,
            model TEXT NOT NULL,
            PRIMARY KEY (source_id, element_id)
        );
        CREATE TABLE IF NOT EXISTS playground_index_meta (
            source_id TEXT PRIMARY KEY REFERENCES sources (id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,
            model TEXT NOT NULL,
            elements INTEGER NOT NULL,
            built_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS playground_conversations (
            id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS playground_conversations_source
            ON playground_conversations (source_id, updated_at);
        CREATE TABLE IF NOT EXISTS playground_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL
                REFERENCES playground_conversations (id) ON DELETE CASCADE,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            retrieved_json TEXT NOT NULL DEFAULT '[]',
            citations_json TEXT NOT NULL DEFAULT '{}',
            provider TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            incomplete INTEGER NOT NULL DEFAULT 0 CHECK (incomplete IN (0, 1))
        );
        CREATE INDEX IF NOT EXISTS playground_messages_conversation
            ON playground_messages (conversation_id, id);
        CREATE TABLE IF NOT EXISTS term_alias_additions (
            term_id TEXT NOT NULL,
            alias TEXT NOT NULL,
            run_id TEXT NOT NULL DEFAULT '',
            concepts_json TEXT NOT NULL DEFAULT '[]',
            added_at TEXT NOT NULL,
            removed_at TEXT,
            PRIMARY KEY (term_id, alias)
        );
        CREATE TABLE IF NOT EXISTS term_refresh_pending (
            term_id TEXT PRIMARY KEY,
            reason TEXT NOT NULL DEFAULT '',
            since TEXT NOT NULL
        )
        """,
    ),
    (
        2,
        # Schema v2: the unified ontology. ontology_snapshots: one row per `build` (its
        # `snapshot` step): the merged model as JSON plus its sources and counts; the
        # revision is the cache key of every derived view (graph, playground index, SPARQL
        # graph), replacing ontology_revision. The playground tables are keyed by the
        # workspace scope instead of a source (the playground reads the latest snapshot).
        """
        CREATE TABLE IF NOT EXISTS ontology_snapshots (
            revision INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            run_id TEXT NOT NULL DEFAULT '',
            sources_json TEXT NOT NULL DEFAULT '[]',
            counts_json TEXT NOT NULL DEFAULT '{}',
            model_json TEXT NOT NULL
        );
        DROP TABLE IF EXISTS ontology_revision;
        DROP TABLE IF EXISTS playground_messages;
        DROP TABLE IF EXISTS playground_conversations;
        DROP TABLE IF EXISTS playground_index_meta;
        DROP TABLE IF EXISTS playground_index;
        CREATE TABLE playground_index (
            scope TEXT NOT NULL,
            element_id TEXT NOT NULL,
            element_type TEXT NOT NULL,
            text_sha TEXT NOT NULL,
            embedding BLOB,
            model TEXT NOT NULL,
            PRIMARY KEY (scope, element_id)
        );
        CREATE TABLE playground_index_meta (
            scope TEXT PRIMARY KEY,
            revision INTEGER NOT NULL,
            model TEXT NOT NULL,
            elements INTEGER NOT NULL,
            built_at TEXT NOT NULL
        );
        CREATE TABLE playground_conversations (
            id TEXT PRIMARY KEY,
            scope TEXT NOT NULL,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX playground_conversations_scope
            ON playground_conversations (scope, updated_at);
        CREATE TABLE playground_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL
                REFERENCES playground_conversations (id) ON DELETE CASCADE,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            retrieved_json TEXT NOT NULL DEFAULT '[]',
            citations_json TEXT NOT NULL DEFAULT '{}',
            provider TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            incomplete INTEGER NOT NULL DEFAULT 0 CHECK (incomplete IN (0, 1))
        );
        CREATE INDEX playground_messages_conversation
            ON playground_messages (conversation_id, id)
        """,
    ),
    (
        3,
        # Schema v3: term_alias_additions.source_id = the documents source whose alignment
        # wrote the synonym (a unified build run has no source of its own, so the run's
        # source_id cannot say it). NULL on older rows: provenance falls back to the run.
        """
        ALTER TABLE term_alias_additions ADD COLUMN source_id TEXT
        """,
    ),
    (
        4,
        # Schema v4: term_legacy_descriptions = Terms whose description an older apply set
        # without recording the text. The judge step confirms each one's baseline (the
        # description its first judge call saw); apply never writes this table, so the
        # state survives an apply that replaces the old record's applied_json. A baseline
        # confirmed under v3 (applied_json.description_baseline, its text) moves over as
        # confirmed; a record without the text is noted unconfirmed.
        """
        CREATE TABLE IF NOT EXISTS term_legacy_descriptions (
            term_id TEXT PRIMARY KEY,
            noted_at TEXT NOT NULL,
            baseline TEXT,
            confirmed_at TEXT
        );
        INSERT INTO term_legacy_descriptions (term_id, noted_at, baseline, confirmed_at)
            SELECT json_extract(applied_json, '$.term_id'), datetime('now'),
                   max(trim(COALESCE(json_extract(applied_json, '$.description'), ''))),
                   datetime('now')
            FROM alignments
            WHERE json_valid(applied_json)
              AND json_extract(applied_json, '$.description_set')
              AND json_extract(applied_json, '$.description_baseline')
              AND json_extract(applied_json, '$.term_id') IS NOT NULL
            GROUP BY json_extract(applied_json, '$.term_id')
        ON CONFLICT (term_id) DO NOTHING;
        INSERT INTO term_legacy_descriptions (term_id, noted_at)
            SELECT DISTINCT json_extract(applied_json, '$.term_id'), datetime('now')
            FROM alignments
            WHERE json_valid(applied_json)
              AND json_extract(applied_json, '$.description_set')
              AND json_extract(applied_json, '$.term_id') IS NOT NULL
              AND trim(COALESCE(json_extract(applied_json, '$.description'), '')) = ''
        ON CONFLICT (term_id) DO NOTHING
        """,
    ),
    (
        5,
        # Schema v5: documents.reader_fingerprint = the reader version and the settings its
        # output depends on (table limits, byte cap, OCR readiness, vision model) when the
        # document was read. A cached read is reused only while it matches; '' on older
        # rows (read again once, kept as is when the chunks come out the same).
        """
        ALTER TABLE documents ADD COLUMN reader_fingerprint TEXT NOT NULL DEFAULT ''
        """,
    ),
    (
        6,
        # Schema v6: review_decisions = a person's decision on a review item (an alignment
        # verdict, a rejected alias, an unaligned concept), one per (kind, subject_key); it
        # overrides the align judge on every later pass and is reflected in the next
        # snapshot by an `apply` run (applied_revision). alignments.judged_json = the
        # judge's verdict a decision replaced on that row, restored when the decision is
        # removed ('{}' on rows no decision touched); alignments_review_idx = the rows the
        # pending review work is read from (decided, or with an upstream write recorded).
        """
        CREATE TABLE IF NOT EXISTS review_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK (kind IN ('alignment', 'alias', 'concept')),
            subject_key TEXT NOT NULL,
            decision TEXT NOT NULL CHECK (decision IN ('accept', 'reject', 'acknowledge')),
            payload_json TEXT NOT NULL DEFAULT '{}',
            note TEXT NOT NULL DEFAULT '',
            decided_by TEXT NOT NULL DEFAULT 'local',
            decided_at TEXT NOT NULL,
            applied_revision INTEGER,
            UNIQUE (kind, subject_key)
        );
        ALTER TABLE alignments ADD COLUMN judged_json TEXT NOT NULL DEFAULT '{}';
        CREATE INDEX IF NOT EXISTS alignments_review_idx ON alignments (concept_id)
            WHERE judged_json != '{}' OR applied_json != '{}'
        """,
    ),
    (
        7,
        # Schema v7: outside-agent access (``ontology/store/agent_tokens.py``).
        # agent_tokens = bearer tokens for MCP and /agent/v1: only the SHA-256 of the token
        # is kept (NULL once revoked: the row stays for the history); revision_pin NULL =
        # follow the latest snapshot. agent_calls = one row per tool call (pruned to the
        # newest rows), surface 'mcp' or 'rest'.
        """
        CREATE TABLE IF NOT EXISTS agent_tokens (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            token_hash TEXT UNIQUE,
            revision_pin INTEGER,
            expires_at TEXT,
            created_at TEXT NOT NULL,
            last_used_at TEXT,
            revoked_at TEXT
        );
        CREATE TABLE IF NOT EXISTS agent_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            token_id TEXT NOT NULL,
            surface TEXT NOT NULL CHECK (surface IN ('mcp', 'rest')),
            tool TEXT NOT NULL,
            ok INTEGER NOT NULL,
            ms INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS agent_calls_token_idx ON agent_calls (token_id)
        """,
    ),
    # Schema v8: projects (:func:`_migrate_v8`, a Python migration: it rebuilds tables).
    (8, lambda conn: _migrate_v8(conn)),
    # Schema v9: accounts (:func:`_migrate_v9`; ``ontology/store/accounts.py``).
    (9, lambda conn: _migrate_v9(conn)),
    # Schema v10: the actionable ontology tables (:func:`_migrate_v10`; no longer read or
    # written, see docs/ARCHITECTURE.md "Unused tables").
    (10, lambda conn: _migrate_v10(conn)),
    # Schema v11: more ``logic_candidates`` columns (:func:`_migrate_v11`).
    (11, lambda conn: _migrate_v11(conn)),
    # Schema v12: function pins of activated actions / workflows and the person an action
    # run was requested for (:func:`_migrate_v12`).
    (12, lambda conn: _migrate_v12(conn)),
    # Schema v13: the rename AutoOntology -> Ontology (:func:`_migrate_v13`).
    (13, lambda conn: _migrate_v13(conn)),
    # Schema v14: playground conversations belong to a user and can be shared with the
    # project; a message records how it was asked (:func:`_migrate_v14`).
    (14, lambda conn: _migrate_v14(conn)),
    # Schema v15: a review decision may be a definition a person wrote for a concept
    # (:func:`_migrate_v15`).
    (15, lambda conn: _migrate_v15(conn)),
    # Schema v16: check questions of the playground (``ontology/playground/checks.py``).
    (
        16,
        """
        CREATE TABLE IF NOT EXISTS playground_checks (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects (id),
            mode TEXT NOT NULL CHECK (mode IN ('chat', 'sparql')),
            question TEXT NOT NULL,
            expect_json TEXT NOT NULL DEFAULT '{}',
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            last_status TEXT CHECK (last_status IN ('pass', 'fail', 'error')),
            last_revision INTEGER,
            last_detail_json TEXT NOT NULL DEFAULT '{}',
            last_run_at TEXT,
            UNIQUE (project_id, mode, question)
        );
        """,
    ),
    # Schema v17: proposals outside agents made (``ontology/store/agent_proposals.py``): a
    # person decides each one in the review inbox; a proposal is never evidence.
    (
        17,
        """
        CREATE TABLE IF NOT EXISTS agent_proposals (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects (id),
            kind TEXT NOT NULL CHECK (kind IN ('synonym', 'definition', 'conflict')),
            concept_id TEXT NOT NULL,
            payload_json TEXT NOT NULL DEFAULT '{}',
            evidence_json TEXT NOT NULL DEFAULT '[]',
            token_id TEXT NOT NULL,
            requested_for TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'accepted', 'rejected')),
            decided_by TEXT,
            decided_at TEXT,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            revision INTEGER,
            fingerprint TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS agent_proposals_pending_uidx
            ON agent_proposals (project_id, fingerprint) WHERE status = 'pending';
        CREATE INDEX IF NOT EXISTS agent_proposals_project_idx
            ON agent_proposals (project_id, status, concept_id)
        """,
    ),
    # Schema v18: the evaluation set of a project and its batch runs
    # (``ontology/store/evaluation.py``): labelled claims, runs of the claim check over all of
    # them, and the per-claim results (the claim text is copied, so deleting an item keeps
    # old runs readable).
    (
        18,
        """
        CREATE TABLE IF NOT EXISTS eval_items (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects (id),
            claim TEXT NOT NULL,
            expected TEXT NOT NULL CHECK (expected IN ('supported', 'contradicted', 'not_found')),
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (project_id, claim)
        );
        CREATE TABLE IF NOT EXISTS eval_runs (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects (id),
            revision INTEGER NOT NULL,
            status TEXT NOT NULL
                CHECK (status IN ('running', 'succeeded', 'failed', 'cancelled')),
            started_by TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            finished_at TEXT,
            error TEXT,
            metrics_json TEXT NOT NULL DEFAULT '{}',
            done INTEGER NOT NULL DEFAULT 0,
            total INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS eval_runs_project_idx
            ON eval_runs (project_id, started_at);
        CREATE TABLE IF NOT EXISTS eval_results (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL REFERENCES eval_runs (id),
            item_id TEXT NOT NULL,
            claim TEXT NOT NULL,
            expected TEXT NOT NULL,
            verdict TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            citations_json TEXT NOT NULL DEFAULT '[]',
            fabricated INTEGER NOT NULL DEFAULT 0,
            ms INTEGER NOT NULL DEFAULT 0,
            UNIQUE (run_id, item_id)
        )
        """,
    ),
    # Schema v19: the sensitivity grade of a source: detected at build time (with its findings)
    # and confirmed by a project owner (``ontology/grades.py``). No project_id: the row
    # cascades from its source, like ``file_manifests``.
    (
        19,
        """
        CREATE TABLE IF NOT EXISTS source_grades (
            source_id TEXT PRIMARY KEY REFERENCES sources (id) ON DELETE CASCADE,
            detected_grade TEXT,
            findings_json TEXT,
            detected_at TEXT,
            confirmed_grade TEXT,
            confirmed_by TEXT,
            confirmed_at TEXT
        )
        """,
    ),
    # Schema v20: publish approval (``ontology/publishing.py``): a project's switch and its
    # published revision, and who made each revision, which revision was published when it
    # was made, and when/by whom it first became the published one
    # (:func:`_migrate_v20`).
    (20, lambda conn: _migrate_v20(conn)),
    # Schema v21: the per-source profile and lineage of a files/database source
    # (``ontology/source_profiles.py``), one row per source, overwritten each build. No
    # project_id: the row cascades from its source, like ``source_grades``.
    (
        21,
        """
        CREATE TABLE IF NOT EXISTS source_profiles (
            source_id TEXT PRIMARY KEY REFERENCES sources (id) ON DELETE CASCADE,
            profile_json TEXT,
            lineage_json TEXT,
            profiled_at TEXT
        )
        """,
    ),
    # Schema v22: per-user clearance (``users.clearance``: existing users become ``R``, so
    # they keep seeing what they saw; a new user starts at ``O``) and the SSO identity
    # columns (:func:`_migrate_v22`).
    (22, lambda conn: _migrate_v22(conn)),
    # Schema v23: single sign-on flow state (``sso_states``): one row per started sign-in,
    # SHA-256 of the state only, single use (``used_at``), 10 minutes, pruned on use.
    (
        23,
        """
        CREATE TABLE IF NOT EXISTS sso_states (
            id_hash TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            data_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used_at TEXT
        )
        """,
    ),
    # Schema v24: ``users.sso_link_allowed``, the one-time permission (``onto user sso
    # <email> --allow-link``) for the next sign-in to link an identity to that account.
    (24, lambda conn: _migrate_v24(conn)),
    # Schema v25: state shared by several service processes (``ONTOLOGY_STORE=postgres``;
    # the columns and tables exist, unused, on SQLite so both schemas stay equal): the
    # owner, heartbeat and cancel flag of runs and evaluation runs, ``run_logs``,
    # ``rate_windows`` (failed logins), ``seen_tokens`` (SAML assertions), and the index
    # the ``lower(email) = lower(?)`` lookup uses.
    (25, lambda conn: _migrate_v25(conn)),
    # Schema v26: the ``queued`` run status (a run waiting for a worker,
    # ``ONTOLOGY_RUN_MODE=queue``) and the one-queued-run-per-project partial index.
    (26, lambda conn: _migrate_v26(conn)),
    # Schema v27: what people confirmed (``ontology/store/confirmations.py``):
    # ``confirmations`` (append-only: a person confirmed or took back a concept, a Term or
    # a relation), ``area_experts`` (who an owner designated as expert of a source) and
    # ``answer_feedback`` (a reader's verdict on a Workbench answer). No foreign key to
    # ``projects``: a release before v27 can still delete a project of a migrated store.
    (
        27,
        """
        CREATE TABLE IF NOT EXISTS confirmations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id TEXT NOT NULL,
            subject_kind TEXT NOT NULL CHECK (subject_kind IN ('concept', 'term', 'relation')),
            subject_key TEXT NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('confirm', 'revoke')),
            origin TEXT NOT NULL DEFAULT 'explicit',
            actor TEXT NOT NULL,
            user_id TEXT,
            at TEXT NOT NULL,
            revision INTEGER,
            fingerprint TEXT NOT NULL DEFAULT '',
            area TEXT NOT NULL DEFAULT '',
            label TEXT NOT NULL DEFAULT '',
            agent_assisted INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS confirmations_subject_idx
            ON confirmations (project_id, subject_kind, subject_key, id);
        CREATE TABLE IF NOT EXISTS area_experts (
            project_id TEXT NOT NULL,
            area TEXT NOT NULL,
            actor TEXT NOT NULL,
            designated_by TEXT NOT NULL,
            designated_at TEXT NOT NULL,
            PRIMARY KEY (project_id, area, actor)
        );
        CREATE TABLE IF NOT EXISTS answer_feedback (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            verdict TEXT NOT NULL CHECK (verdict IN ('right', 'wrong')),
            question TEXT NOT NULL DEFAULT '',
            answer TEXT NOT NULL DEFAULT '',
            conversation_id TEXT NOT NULL DEFAULT '',
            message_id TEXT NOT NULL DEFAULT '',
            evidence_json TEXT NOT NULL DEFAULT '[]',
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            user_id TEXT,
            created_at TEXT NOT NULL,
            revision INTEGER,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'resolved', 'dismissed', 'noted')),
            decided_by TEXT,
            decided_at TEXT,
            decision_note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS answer_feedback_project_idx
            ON answer_feedback (project_id, status, created_at)
        """,
    ),
]

#: Indexes a store may lack although it reached their schema version (added to a migration
#: before it was released): created on open, ``(min version, statement)``.
ENSURED_INDEXES: list[tuple[int, str]] = [
    (
        6,
        "CREATE INDEX IF NOT EXISTS alignments_review_idx ON alignments (concept_id) "
        "WHERE judged_json != '{}' OR applied_json != '{}'",
    ),
]


#: The project every pre-v8 row belongs to (its slug starts as ``default`` and becomes the
#: workspace's slug the first time the app opens the store, see :meth:`Store.__init__`).
DEFAULT_PROJECT_ID = "prj_default"
SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,23}$")
#: Slugs a project may not take: ``r<4+ digits>`` is the name of a legacy (pre-projects)
#: revision folder in the exports root (``export_job.LEGACY_ENTRY``).
RESERVED_SLUG_RE = re.compile(r"r\d{4,}")
SLUG_MAX = 24
#: ``save_snapshot(base_revision=...)``: record the project's published revision while publish
#: approval is on (read under the write lock), None while it is off.
BASE_FROM_PROJECT = -1
#: store_meta keys: the default project's id; set while the default project still waits for
#: its workspace slug (removed once it got one).
META_DEFAULT_PROJECT = "default_project_id"
META_SLUG_PENDING = "default_project_slug_pending"

#: The tables with a ``project_id`` column :meth:`Store.delete_project` empties of the
#: project (``DELETE ... WHERE project_id = ?``), in an order the foreign keys allow (only
#: ``memberships`` cascades from ``projects``). Their child tables without a
#: ``project_id`` go first (eval_results, agent_calls, steps) or cascade (the sources'
#: documents/chunks/concepts/..., the conversations' messages).
PROJECT_DELETE_TABLES = (
    "confirmations",
    "area_experts",
    "answer_feedback",
    "eval_runs",
    "eval_items",
    "agent_proposals",
    "agent_tokens",
    "playground_conversations",
    "playground_index",
    "playground_index_meta",
    "playground_checks",
    "review_decisions",
    "ontology_snapshots",
    "runs",
    "sources",
    "source_leases",
    # the unused v10 tables (docs/ARCHITECTURE.md "Unused tables")
    "object_edits",
    "action_runs",
    "workflow_runs",
    "logic_candidates",
    "logic_def_history",
    "logic_defs",
    "object_types",
    "memberships",
)
#: Tables with a ``project_id`` whose rows outlive the project on purpose.
PROJECT_TABLES_KEPT = {"audit_log"}
#: What :meth:`Store.project_delete_impact` counts: ``{key: table}``, each table one of
#: :data:`PROJECT_DELETE_TABLES` (the rows :meth:`Store.delete_project` removes).
PROJECT_IMPACT_TABLES = {
    "revisions": "ontology_snapshots",
    "review_decisions": "review_decisions",
    "playground_conversations": "playground_conversations",
    "eval_items": "eval_items",
    "agent_proposals": "agent_proposals",
    "members": "memberships",
}


def project_slug_from_workspace(workspace: str) -> str:
    """A valid project slug for a workspace name: lower-cased, runs of other characters
    folded to ``-``, ``p-`` in front of a leading digit, cut to 24 characters; ``default``
    when nothing usable is left."""
    slug = re.sub(r"[^a-z0-9]+", "-", (workspace or "").strip().lower()).strip("-")
    if slug and not slug[0].isalpha():
        slug = "p-" + slug
    if RESERVED_SLUG_RE.fullmatch(slug):
        slug = "p-" + slug
    slug = slug[:SLUG_MAX].rstrip("-")
    return slug if slug_allowed(slug) else "default"


def slug_allowed(slug: str) -> bool:
    """True for a valid, unreserved project slug."""
    return bool(SLUG_RE.fullmatch(slug)) and not RESERVED_SLUG_RE.fullmatch(slug)


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _sequence(conn: sqlite3.Connection, table: str) -> int | None:
    """The AUTOINCREMENT sequence of *table* (None: no AUTOINCREMENT table has one yet)."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
    ).fetchone()
    if not exists:
        return None
    row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()
    return int(row[0]) if row else None


def _rebuild(
    conn: sqlite3.Connection,
    table: str,
    create: str,
    *,
    project_expr: str,
    extra: dict[str, str] | None = None,
    indexes: tuple[str, ...] = (),
) -> None:
    """Rebuild *table* as *create* (``{t}`` = the table name): create ``<table>__v8``, copy
    every column the two shapes share (``project_id`` from the old row when it has one,
    else *project_expr*; *extra* = other new columns' expressions when the old row lacks
    them), drop the old table, rename the copy, recreate *indexes*. Row counts are checked.
    Child tables keep referencing the table by name, so their foreign keys stay valid; the
    caller runs with ``PRAGMA foreign_keys = OFF`` so the drop cascades nothing."""
    tmp = f"{table}__v8"
    old = _columns(conn, table)
    conn.execute(f"DROP TABLE IF EXISTS {tmp}")
    conn.execute(create.replace("{t}", tmp))
    new = _columns(conn, tmp)
    exprs = dict(extra or {})
    exprs["project_id"] = (
        f"COALESCE(project_id, {project_expr})" if "project_id" in old else project_expr
    )
    cols, values = [], []
    for col in new:
        if col in old and col != "project_id":
            cols.append(col)
            values.append(col)
        elif col in exprs:
            cols.append(col)
            values.append(exprs[col])
    before = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    conn.execute(f"INSERT INTO {tmp} ({', '.join(cols)}) SELECT {', '.join(values)} FROM {table}")
    after = conn.execute(f"SELECT count(*) FROM {tmp}").fetchone()[0]
    if after != before:
        raise RuntimeError(f"migration v8: {table} kept {after} of {before} rows")
    # AUTOINCREMENT: never hand out an id again that the old table already used (its
    # highest row may have been deleted, so max(id) of the copy can be below its sequence)
    old_seq = _sequence(conn, table)
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {tmp} RENAME TO {table}")
    if old_seq is not None and old_seq > (_sequence(conn, table) or 0):
        updated = conn.execute(
            "UPDATE sqlite_sequence SET seq = ? WHERE name = ?", (old_seq, table)
        ).rowcount
        if not updated:
            conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, old_seq))
    for statement in indexes:
        conn.execute(statement)


def _migrate_v8(conn: sqlite3.Connection) -> None:
    """Schema v8: projects.

    ``projects`` holds the projects (slug ``^[a-z][a-z0-9-]{1,23}$``, checked in Python);
    ``store_meta`` names the default project (:data:`DEFAULT_PROJECT_ID`), which every
    earlier row is backfilled to. Its slug starts as ``default`` with a pending mark that
    :meth:`Store.__init__` resolves to the workspace's slug the first time the store is
    opened with one (the migration itself has no settings).

    ``project_id`` (NOT NULL, references ``projects``) is added by rebuilding: ``sources``
    (UNIQUE ``(project_id, name)``), ``runs`` (a run of a source takes the source's
    project), ``review_decisions`` (UNIQUE ``(project_id, kind, subject_key)``),
    ``agent_tokens``, ``source_leases`` (key ``(project_id, source_name)``) and the three
    playground tables, which keep their ``scope`` column as a key inside the project.
    ``ontology_snapshots`` gets a store-wide surrogate ``id`` and a per-project
    ``revision`` (UNIQUE ``(project_id, revision)``); existing rows keep ``id = revision =``
    their old revision, so every stored revision number (``review_decisions.applied_revision``,
    ``agent_tokens.revision_pin``, ``playground_index_meta.revision``, run params, export
    folders) keeps meaning the same snapshot, now read as (the row's project, revision).

    Safe to re-run over tables that already have the v8 shape (a downgraded
    ``schema_version``): columns present are copied, never reset."""
    default = repr(DEFAULT_PROJECT_ID)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, slug TEXT NOT NULL UNIQUE, "
        "name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, "
        "archived_at TEXT)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS store_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    inserted = conn.execute(
        "INSERT OR IGNORE INTO projects (id, slug, name, description, created_at) "
        "VALUES (?, 'default', 'default', '', ?)",
        (DEFAULT_PROJECT_ID, now_iso()),
    ).rowcount
    conn.execute(
        "INSERT OR IGNORE INTO store_meta (key, value) VALUES (?, ?)",
        (META_DEFAULT_PROJECT, DEFAULT_PROJECT_ID),
    )
    if inserted:
        conn.execute(
            "INSERT OR IGNORE INTO store_meta (key, value) VALUES (?, '1')", (META_SLUG_PENDING,)
        )
    ref = "project_id TEXT NOT NULL REFERENCES projects (id)"
    _rebuild(
        conn,
        "sources",
        f"""CREATE TABLE {{t}} (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('files', 'database', 'documents')),
            locator TEXT NOT NULL,
            pg_database TEXT,
            catalog_database_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            {ref},
            UNIQUE (project_id, name)
        )""",
        project_expr=default,
    )
    _rebuild(
        conn,
        "runs",
        f"""CREATE TABLE {{t}} (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            source_id TEXT,
            status TEXT NOT NULL
                CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'cancelled')),
            started_at TEXT,
            finished_at TEXT,
            error TEXT,
            params_json TEXT NOT NULL DEFAULT '{{}}',
            {ref}
        )""",
        project_expr=(
            f"COALESCE((SELECT s.project_id FROM sources s WHERE s.id = runs.source_id), {default})"
        ),
        indexes=(
            "CREATE INDEX runs_source_idx ON runs (source_id, started_at)",
            "CREATE INDEX runs_project_idx ON runs (project_id, kind, started_at)",
        ),
    )
    _rebuild(
        conn,
        "review_decisions",
        f"""CREATE TABLE {{t}} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK (kind IN ('alignment', 'alias', 'concept')),
            subject_key TEXT NOT NULL,
            decision TEXT NOT NULL CHECK (decision IN ('accept', 'reject', 'acknowledge')),
            payload_json TEXT NOT NULL DEFAULT '{{}}',
            note TEXT NOT NULL DEFAULT '',
            decided_by TEXT NOT NULL DEFAULT 'local',
            decided_at TEXT NOT NULL,
            applied_revision INTEGER,
            {ref},
            UNIQUE (project_id, kind, subject_key)
        )""",
        project_expr=default,
    )
    _rebuild(
        conn,
        "agent_tokens",
        f"""CREATE TABLE {{t}} (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            token_hash TEXT UNIQUE,
            revision_pin INTEGER,
            expires_at TEXT,
            created_at TEXT NOT NULL,
            last_used_at TEXT,
            revoked_at TEXT,
            {ref}
        )""",
        project_expr=default,
        indexes=("CREATE INDEX agent_tokens_project_idx ON agent_tokens (project_id)",),
    )
    _rebuild(
        conn,
        "source_leases",
        f"""CREATE TABLE {{t}} (
            {ref},
            source_name TEXT NOT NULL,
            token TEXT NOT NULL,
            operation TEXT NOT NULL,
            pid INTEGER NOT NULL,
            acquired_at TEXT NOT NULL,
            expires_at REAL NOT NULL,
            PRIMARY KEY (project_id, source_name)
        )""",
        project_expr=default,
    )
    _rebuild(
        conn,
        "playground_index",
        f"""CREATE TABLE {{t}} (
            {ref},
            scope TEXT NOT NULL,
            element_id TEXT NOT NULL,
            element_type TEXT NOT NULL,
            text_sha TEXT NOT NULL,
            embedding BLOB,
            model TEXT NOT NULL,
            PRIMARY KEY (project_id, scope, element_id)
        )""",
        project_expr=default,
    )
    _rebuild(
        conn,
        "playground_index_meta",
        f"""CREATE TABLE {{t}} (
            {ref},
            scope TEXT NOT NULL,
            revision INTEGER NOT NULL,
            model TEXT NOT NULL,
            elements INTEGER NOT NULL,
            built_at TEXT NOT NULL,
            PRIMARY KEY (project_id, scope)
        )""",
        project_expr=default,
    )
    _rebuild(
        conn,
        "playground_conversations",
        f"""CREATE TABLE {{t}} (
            id TEXT PRIMARY KEY,
            scope TEXT NOT NULL,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            {ref}
        )""",
        project_expr=default,
        indexes=(
            "CREATE INDEX playground_conversations_scope "
            "ON playground_conversations (project_id, scope, updated_at)",
        ),
    )
    _rebuild(
        conn,
        "ontology_snapshots",
        f"""CREATE TABLE {{t}} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            {ref},
            revision INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            run_id TEXT NOT NULL DEFAULT '',
            sources_json TEXT NOT NULL DEFAULT '[]',
            counts_json TEXT NOT NULL DEFAULT '{{}}',
            model_json TEXT NOT NULL,
            UNIQUE (project_id, revision)
        )""",
        project_expr=default,
        extra={"id": "revision"},  # pre-v8 rows: surrogate id = the old global revision
    )
    rebuilt = (
        "sources",
        "runs",
        "review_decisions",
        "agent_tokens",
        "source_leases",
        "playground_index",
        "playground_index_meta",
        "playground_conversations",
        "playground_messages",
        "ontology_snapshots",
    )
    for table in rebuilt:
        bad = conn.execute(f"PRAGMA foreign_key_check({table})").fetchall()
        if bad:
            raise RuntimeError(f"migration v8: {table} has dangling references: {bad[:3]}")


#: Schema v9 tables (every statement is idempotent: a downgraded ``schema_version`` re-runs
#: the migration without touching rows).
_V9_STATEMENTS = (
    # users: email is unique without regard to case (stored lower-cased); pw_hash NULL =
    # no password yet (invited, or magic links only); disabled_at set = refused everywhere.
    """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT NOT NULL UNIQUE COLLATE NOCASE,
        name TEXT NOT NULL DEFAULT '',
        pw_hash TEXT,
        is_admin INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        disabled_at TEXT,
        last_login_at TEXT
    )""",
    # sessions: the cookie holds a random id, the row only its SHA-256 (hex).
    """CREATE TABLE IF NOT EXISTS sessions (
        id_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        ip TEXT NOT NULL DEFAULT '',
        user_agent TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions (user_id)",
    "CREATE INDEX IF NOT EXISTS sessions_expires_idx ON sessions (expires_at)",
    # login_tokens: single-use links (magic login, invitation, password reset), SHA-256 only.
    """CREATE TABLE IF NOT EXISTS login_tokens (
        id_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        purpose TEXT NOT NULL CHECK (purpose IN ('magic', 'invite', 'reset')),
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS login_tokens_user_idx ON login_tokens (user_id, purpose)",
    """CREATE TABLE IF NOT EXISTS memberships (
        project_id TEXT NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('owner', 'editor', 'reviewer', 'viewer')),
        created_at TEXT NOT NULL,
        PRIMARY KEY (project_id, user_id)
    )""",
    "CREATE INDEX IF NOT EXISTS memberships_user_idx ON memberships (user_id)",
    # audit_log: no foreign keys -- the history outlives the users and projects it names.
    """CREATE TABLE IF NOT EXISTS audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL,
        user_id TEXT,
        project_id TEXT,
        action TEXT NOT NULL,
        target TEXT NOT NULL DEFAULT '',
        detail_json TEXT NOT NULL DEFAULT '{}',
        ip TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS audit_log_project_idx ON audit_log (project_id, id)",
    "CREATE INDEX IF NOT EXISTS audit_log_user_idx ON audit_log (user_id, id)",
)


def _migrate_v9(conn: sqlite3.Connection) -> None:
    """Schema v9: accounts. ``users``, ``sessions``, ``login_tokens``, ``memberships``
    (a user's role in a project), ``audit_log``, and ``agent_tokens.created_by`` (the user
    who issued a token; NULL for the tokens from before accounts). Existing rows are not
    touched; safe to re-run."""
    for statement in _V9_STATEMENTS:
        conn.execute(statement)
    if "created_by" not in _columns(conn, "agent_tokens"):
        conn.execute("ALTER TABLE agent_tokens ADD COLUMN created_by TEXT")


#: Schema v10 tables: the actionable ontology. Every table is per project and every
#: statement is idempotent (a downgraded ``schema_version`` re-runs the migration).
_V10_STATEMENTS = (
    # object_types: a class of the snapshot bound to one source table (key and title
    # columns, links from foreign-key properties). ``proposed`` (inferred, waiting in the
    # review inbox) -> ``active`` (accepted) | ``retired`` (rejected); an active type whose
    # class, table or columns are gone is ``broken`` (broken_reason) until they are back.
    # columns_json = the table's columns [{name, type}] as last read; key_origin = pk |
    # inferred | manual; key_checked = the key was verified unique and non-null on the
    # source; validated_revision = the snapshot it was last checked against.
    """CREATE TABLE IF NOT EXISTS object_types (
        project_id TEXT NOT NULL REFERENCES projects (id),
        id TEXT PRIMARY KEY,
        class_local TEXT NOT NULL,
        label TEXT NOT NULL DEFAULT '',
        source_name TEXT NOT NULL DEFAULT '',
        schema_name TEXT NOT NULL DEFAULT '',
        table_name TEXT NOT NULL DEFAULT '',
        key_columns_json TEXT NOT NULL DEFAULT '[]',
        title_column TEXT NOT NULL DEFAULT '',
        links_json TEXT NOT NULL DEFAULT '[]',
        columns_json TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'proposed'
            CHECK (status IN ('proposed', 'active', 'broken', 'retired')),
        broken_reason TEXT NOT NULL DEFAULT '',
        key_origin TEXT NOT NULL DEFAULT 'inferred'
            CHECK (key_origin IN ('pk', 'inferred', 'manual')),
        key_checked INTEGER NOT NULL DEFAULT 0,
        validated_revision INTEGER,
        decided_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (project_id, class_local)
    )""",
    # logic_defs: function / action / workflow definitions (spec_json), versioned
    # (logic_def_history keeps every version), governed draft -> active -> retired, and
    # broken while a reference of the spec is missing from the ontology.
    """CREATE TABLE IF NOT EXISTS logic_defs (
        project_id TEXT NOT NULL REFERENCES projects (id),
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('function', 'action', 'workflow')),
        name TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'draft'
            CHECK (status IN ('draft', 'active', 'retired', 'broken')),
        spec_json TEXT NOT NULL DEFAULT '{}',
        origin TEXT NOT NULL DEFAULT 'manual' CHECK (origin IN ('manual', 'extracted')),
        evidence_json TEXT NOT NULL DEFAULT '[]',
        broken_reason TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (project_id, kind, name)
    )""",
    """CREATE TABLE IF NOT EXISTS logic_def_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id TEXT NOT NULL REFERENCES projects (id),
        def_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        spec_json TEXT NOT NULL,
        status TEXT NOT NULL,
        changed_by TEXT NOT NULL DEFAULT '',
        changed_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS logic_def_history_def_idx ON logic_def_history (def_id, version)",
    # logic_candidates: definitions a `logic` run extracted from documents (errors_json:
    # what failed validation; evidence_json: the quotes they rest on).
    """CREATE TABLE IF NOT EXISTS logic_candidates (
        project_id TEXT NOT NULL REFERENCES projects (id),
        id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL CHECK (kind IN ('function', 'action', 'workflow')),
        name TEXT NOT NULL,
        spec_json TEXT NOT NULL DEFAULT '{}',
        errors_json TEXT NOT NULL DEFAULT '[]',
        evidence_json TEXT NOT NULL DEFAULT '[]',
        confidence REAL,
        source_id TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS logic_candidates_project_idx "
    "ON logic_candidates (project_id, kind, name)",
    # action_runs: one action invocation, from preview to apply / revert.
    """CREATE TABLE IF NOT EXISTS action_runs (
        project_id TEXT NOT NULL REFERENCES projects (id),
        id TEXT PRIMARY KEY,
        action_name TEXT NOT NULL,
        action_version INTEGER NOT NULL DEFAULT 1,
        object_type TEXT NOT NULL DEFAULT '',
        object_key TEXT NOT NULL DEFAULT '',
        params_json TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL CHECK (status IN ('previewed', 'pending_approval', 'approved',
            'rejected', 'applied', 'failed', 'reverted')),
        requested_by TEXT NOT NULL DEFAULT '',
        via TEXT NOT NULL DEFAULT 'ui' CHECK (via IN ('ui', 'cli', 'agent', 'workflow')),
        token_id TEXT,
        workflow_run_id TEXT,
        approver TEXT,
        approval_role TEXT,
        preview_json TEXT NOT NULL DEFAULT '{}',
        result_json TEXT NOT NULL DEFAULT '{}',
        error TEXT,
        idempotency_key TEXT,
        created_at TEXT NOT NULL,
        decided_at TEXT,
        applied_at TEXT,
        reverted_at TEXT,
        UNIQUE (project_id, idempotency_key)
    )""",
    "CREATE INDEX IF NOT EXISTS action_runs_project_idx "
    "ON action_runs (project_id, status, created_at)",
    "CREATE INDEX IF NOT EXISTS action_runs_object_idx "
    "ON action_runs (project_id, object_type, object_key)",
    # object_edits: the edit layer over source rows (sources are never written).
    # source_value_json = the source's value when the edit was made (a different current
    # value is a conflict); operational = a property that is no source column.
    """CREATE TABLE IF NOT EXISTS object_edits (
        project_id TEXT NOT NULL REFERENCES projects (id),
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        object_type TEXT NOT NULL,
        object_key TEXT NOT NULL,
        property TEXT NOT NULL,
        old_value_json TEXT NOT NULL DEFAULT 'null',
        new_value_json TEXT NOT NULL DEFAULT 'null',
        source_value_json TEXT NOT NULL DEFAULT 'null',
        operational INTEGER NOT NULL DEFAULT 0,
        action_run_id TEXT,
        edited_by TEXT NOT NULL DEFAULT '',
        edited_at TEXT NOT NULL,
        reverted_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS object_edits_object_idx "
    "ON object_edits (project_id, object_type, object_key, property, id)",
    "CREATE INDEX IF NOT EXISTS object_edits_run_idx ON object_edits (action_run_id)",
    # workflow_runs: one firing of a workflow; (workflow, fire_slot) unique so a schedule
    # slot fires once however many ticks see it.
    """CREATE TABLE IF NOT EXISTS workflow_runs (
        project_id TEXT NOT NULL REFERENCES projects (id),
        id TEXT PRIMARY KEY,
        workflow_name TEXT NOT NULL,
        workflow_version INTEGER NOT NULL DEFAULT 1,
        trigger TEXT NOT NULL CHECK (trigger IN ('schedule', 'on_action', 'manual')),
        fire_slot TEXT NOT NULL,
        status TEXT NOT NULL
            CHECK (status IN ('running', 'paused', 'succeeded', 'failed', 'cancelled')),
        started_by TEXT NOT NULL DEFAULT '',
        steps_json TEXT NOT NULL DEFAULT '[]',
        summary_json TEXT NOT NULL DEFAULT '{}',
        error TEXT,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        UNIQUE (project_id, workflow_name, fire_slot)
    )""",
)

#: review_decisions as of v10: the kinds ``object`` (an object type proposal) and
#: ``logic`` (an extracted logic candidate) join the ontology kinds.
_V10_REVIEW_DECISIONS = """CREATE TABLE {t} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL
        CHECK (kind IN ('alignment', 'alias', 'concept', 'object', 'logic')),
    subject_key TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('accept', 'reject', 'acknowledge')),
    payload_json TEXT NOT NULL DEFAULT '{}',
    note TEXT NOT NULL DEFAULT '',
    decided_by TEXT NOT NULL DEFAULT 'local',
    decided_at TEXT NOT NULL,
    applied_revision INTEGER,
    project_id TEXT NOT NULL REFERENCES projects (id),
    UNIQUE (project_id, kind, subject_key)
)"""


def _migrate_v10(conn: sqlite3.Connection) -> None:
    """Schema v10: the actionable ontology. ``object_types``, ``logic_defs`` (+
    ``logic_def_history``), ``logic_candidates``, ``action_runs``, ``object_edits``,
    ``workflow_runs``; ``agent_tokens.scopes`` (a JSON list, ``["read"]`` for every
    existing token); ``review_decisions`` rebuilt with the kinds ``object`` and ``logic``
    (rows kept). Safe to re-run."""
    for statement in _V10_STATEMENTS:
        conn.execute(statement)
    if "scopes" not in _columns(conn, "agent_tokens"):
        conn.execute(
            "ALTER TABLE agent_tokens ADD COLUMN scopes TEXT NOT NULL DEFAULT '[\"read\"]'"
        )
    current = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'review_decisions'"
    ).fetchone()
    if current is None or "'object'" not in (current[0] or ""):
        _rebuild(
            conn,
            "review_decisions",
            _V10_REVIEW_DECISIONS,
            project_expr=repr(DEFAULT_PROJECT_ID),
        )


#: v11 columns of ``logic_candidates``: the model's rationale, the hash of the normalized
#: spec (dedupe), whether any evidence quote was verified, the document it came from.
_V11_CANDIDATE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("rationale", "TEXT NOT NULL DEFAULT ''"),
    ("spec_hash", "TEXT NOT NULL DEFAULT ''"),
    ("evidence_verified", "INTEGER NOT NULL DEFAULT 0"),
    ("document", "TEXT NOT NULL DEFAULT ''"),
)


def _migrate_v11(conn: sqlite3.Connection) -> None:
    """Schema v11: ``logic_candidates`` gets :data:`_V11_CANDIDATE_COLUMNS`. Safe to
    re-run."""
    have = set(_columns(conn, "logic_candidates"))
    for name, decl in _V11_CANDIDATE_COLUMNS:
        if name not in have:
            conn.execute(f"ALTER TABLE logic_candidates ADD COLUMN {name} {decl}")


def _migrate_v12(conn: sqlite3.Connection) -> None:
    """Schema v12: ``logic_defs.function_pins_json`` (the versions of the functions an
    action or workflow used when it was activated; NULL: never pinned, pinned on first use)
    and ``action_runs.requested_for`` (the person a run was requested for: the requester,
    or an agent token's creator -- four-eyes compares it too). Existing runs get their
    requester, agent runs their token creator's email. Safe to re-run."""
    if "function_pins_json" not in _columns(conn, "logic_defs"):
        conn.execute("ALTER TABLE logic_defs ADD COLUMN function_pins_json TEXT")
    if "requested_for" not in _columns(conn, "action_runs"):
        conn.execute("ALTER TABLE action_runs ADD COLUMN requested_for TEXT NOT NULL DEFAULT ''")
        conn.execute("UPDATE action_runs SET requested_for = requested_by WHERE via != 'agent'")
        conn.execute(
            "UPDATE action_runs SET requested_for = coalesce((SELECT lower(u.email) "
            "FROM agent_tokens t JOIN users u ON u.id = t.created_by "
            "WHERE t.id = action_runs.token_id), '') WHERE via = 'agent'"
        )


#: Prefix of a files source's local database before the rename to Ontology (0.3.0).
LEGACY_SOURCE_DB_PREFIX = "autoontology_src_"


def _migrate_v13(conn: sqlite3.Connection) -> None:
    """Schema v13: the product was renamed AutoOntology -> Ontology (0.3.0) and its local
    databases with it (``autoontology_src_<name>`` -> ``ontology_src_<name>``; the
    operator renames the Postgres databases with ``ALTER DATABASE ... RENAME``). The one
    persisted copy of such a name is ``sources.pg_database`` of files sources (NULL there
    already means the current prefix). Database sources keep their URL: it names a database
    the user chose. Safe to re-run."""
    legacy = LEGACY_SOURCE_DB_PREFIX
    conn.execute(
        "UPDATE sources SET pg_database = ? || substr(pg_database, ?) "
        "WHERE substr(pg_database, 1, ?) = ?",
        ("ontology_src_", len(legacy) + 1, len(legacy), legacy),
    )


def _migrate_v22(conn: sqlite3.Connection) -> None:
    """Schema v22: ``users.clearance`` (existing rows become ``R`` once, when the column is
    added; a re-run keeps what was set since) and ``users.sso_issuer`` / ``sso_subject`` with a
    unique index on the pair where both are set. Safe to re-run."""
    have = set(_columns(conn, "users"))
    if "clearance" not in have:
        conn.execute("ALTER TABLE users ADD COLUMN clearance TEXT NOT NULL DEFAULT 'O'")
        conn.execute("UPDATE users SET clearance = 'R'")
    for column in ("sso_issuer", "sso_subject"):
        if column not in have:
            conn.execute(f"ALTER TABLE users ADD COLUMN {column} TEXT")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS users_sso_idx ON users (sso_issuer, sso_subject) "
        "WHERE sso_issuer IS NOT NULL AND sso_subject IS NOT NULL"
    )


def _migrate_v24(conn: sqlite3.Connection) -> None:
    """Schema v24: ``users.sso_link_allowed`` (0/1, default 0). Safe to re-run."""
    if "sso_link_allowed" not in set(_columns(conn, "users")):
        conn.execute("ALTER TABLE users ADD COLUMN sso_link_allowed INTEGER NOT NULL DEFAULT 0")


def _migrate_v25(conn: sqlite3.Connection) -> None:
    """Schema v25 (see :data:`MIGRATIONS`). Safe to re-run."""
    for table in ("runs", "eval_runs"):
        have = set(_columns(conn, table))
        if "owner" not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN owner TEXT")
        if "heartbeat_at" not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN heartbeat_at TEXT")
        if "cancel_requested" not in have:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0"
            )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS run_logs (run_id TEXT NOT NULL, seq INTEGER NOT NULL, "
        "ts TEXT NOT NULL, line TEXT NOT NULL, PRIMARY KEY (run_id, seq))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS rate_windows (key TEXT NOT NULL, window_start INTEGER NOT "
        "NULL, count INTEGER NOT NULL, PRIMARY KEY (key, window_start))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS seen_tokens (id_hash TEXT PRIMARY KEY, expires_at REAL "
        "NOT NULL)"
    )
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_uidx ON users (lower(email))")


def _migrate_v26(conn: sqlite3.Connection) -> None:
    """Schema v26 (see :data:`MIGRATIONS`): ``runs.status`` also allows ``queued``. A CHECK
    cannot be altered on SQLite, so the table is rebuilt. Safe to re-run."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'runs'").fetchone()[0]
    if "'queued'" not in sql:
        _rebuild(
            conn,
            "runs",
            """CREATE TABLE {t} (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            source_id TEXT,
            status TEXT NOT NULL
                CHECK (status IN ('pending', 'queued', 'running', 'succeeded', 'failed',
                                  'cancelled')),
            started_at TEXT,
            finished_at TEXT,
            error TEXT,
            params_json TEXT NOT NULL DEFAULT '{}',
            project_id TEXT NOT NULL REFERENCES projects (id),
            owner TEXT,
            heartbeat_at TEXT,
            cancel_requested INTEGER NOT NULL DEFAULT 0
        )""",
            project_expr="project_id",
            indexes=(
                "CREATE INDEX runs_source_idx ON runs (source_id, started_at)",
                "CREATE INDEX runs_project_idx ON runs (project_id, kind, started_at)",
            ),
        )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS runs_queued_project_uidx ON runs (project_id) "
        "WHERE status = 'queued'"
    )


def _migrate_v20(conn: sqlite3.Connection) -> None:
    """Schema v20: ``projects.publish_approval`` / ``published_revision`` and the creator,
    base revision and first-publication columns of ``ontology_snapshots``. Safe to re-run."""
    have = set(_columns(conn, "projects"))
    if "publish_approval" not in have:
        conn.execute("ALTER TABLE projects ADD COLUMN publish_approval INTEGER NOT NULL DEFAULT 0")
    if "published_revision" not in have:
        conn.execute("ALTER TABLE projects ADD COLUMN published_revision INTEGER")
    have = set(_columns(conn, "ontology_snapshots"))
    for column, ddl in (
        ("created_by", "TEXT"),
        ("created_by_user_id", "TEXT"),
        ("base_revision", "INTEGER"),
        ("published_at", "TEXT"),
        ("published_by", "TEXT"),
    ):
        if column not in have:
            conn.execute(f"ALTER TABLE ontology_snapshots ADD COLUMN {column} {ddl}")


def _migrate_v15(conn: sqlite3.Connection) -> None:
    """Schema v15: ``review_decisions`` rebuilt with the kind ``definition`` (rows kept).
    Safe to re-run."""
    current = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'review_decisions'"
    ).fetchone()
    if current is None or "'definition'" not in (current[0] or ""):
        _rebuild(
            conn,
            "review_decisions",
            _V10_REVIEW_DECISIONS.replace("'logic')", "'logic', 'definition')"),
            project_expr=repr(DEFAULT_PROJECT_ID),
        )


def _migrate_v14(conn: sqlite3.Connection) -> None:
    """Schema v14: a playground conversation has an owner (``owner_id``: the user's id;
    NULL: started without accounts, or before v14) and a ``visibility`` (``private``: the
    owner only; ``project``: every member of the project may read it). Conversations from
    before v14 were the project's, so they stay readable by its members (``project``).
    A message records how it was asked (``mode``: chat, sql or sparql) and, for a data
    question or a query, what came back (``payload_json``). Safe to re-run."""
    have = set(_columns(conn, "playground_conversations"))
    if "owner_id" not in have:
        conn.execute("ALTER TABLE playground_conversations ADD COLUMN owner_id TEXT")
    if "owner_name" not in have:
        conn.execute(
            "ALTER TABLE playground_conversations ADD COLUMN owner_name TEXT NOT NULL DEFAULT ''"
        )
    if "visibility" not in have:
        conn.execute(
            "ALTER TABLE playground_conversations ADD COLUMN visibility TEXT NOT NULL "
            "DEFAULT 'private'"
        )
        conn.execute("UPDATE playground_conversations SET visibility = 'project'")
    have = set(_columns(conn, "playground_messages"))
    if "mode" not in have:
        conn.execute("ALTER TABLE playground_messages ADD COLUMN mode TEXT NOT NULL DEFAULT 'chat'")
    if "payload_json" not in have:
        conn.execute(
            "ALTER TABLE playground_messages ADD COLUMN payload_json TEXT NOT NULL DEFAULT '{}'"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS playground_conversations_owner "
        "ON playground_conversations (project_id, owner_id, updated_at)"
    )


def _ensure_indexes(conn: sqlite3.Connection, version: int) -> None:
    for since, statement in ENSURED_INDEXES:
        if version >= since:
            conn.execute(statement)


#: The store file in a home, and its name before the rename to Ontology (0.3.0).
HOME_DB_NAME = "ontology.db"
LEGACY_HOME_DB_NAME = "autoontology.db"


def home_db_path(home: Path | str) -> Path:
    """``<home>/ontology.db``. A home last used before the rename holds
    ``autoontology.db`` instead: when the new file is missing and the old one exists, it is
    renamed (with its ``-wal``/``-shm`` side files) once, here, before anything opens it."""
    home = Path(home)
    path = home / HOME_DB_NAME
    legacy = home / LEGACY_HOME_DB_NAME
    if not path.exists() and legacy.is_file():
        for suffix in ("-wal", "-shm"):
            side = home / (LEGACY_HOME_DB_NAME + suffix)
            if side.exists() and not (home / (HOME_DB_NAME + suffix)).exists():
                os.replace(side, home / (HOME_DB_NAME + suffix))
        os.replace(legacy, path)
    return path


#: Seconds a lease stays valid without a heartbeat (the holder refreshes it every third).
LEASE_TTL_S = 120.0


class SourceBusy(RuntimeError):
    """Another operation holds the source's lease (an HTTP 409 for the API)."""

    def __init__(self, name: str, operation: str, pid: int) -> None:
        super().__init__(
            f"source {name!r} already has an active {operation} (pid {pid}); wait for it to finish"
        )
        self.name, self.operation, self.pid = name, operation, pid


class LeaseLost(RuntimeError):
    """The operation's lease is no longer its own: it must stop before mutating more."""


@dataclass
class Lease:
    store: Store
    token: str
    names: list[str]
    operation: str
    lost: threading.Event

    def owned(self) -> bool:
        """True while every reserved name still carries this lease's token."""
        if self.lost.is_set():
            return False
        with self.store._conn() as conn:
            n = conn.execute(
                "SELECT count(*) FROM source_leases WHERE token = ?", (self.token,)
            ).fetchone()[0]
        if n != len(self.names):
            self.lost.set()
        return not self.lost.is_set()

    def check(self) -> None:
        if not self.owned():
            raise LeaseLost(
                f"lease lost: the {self.operation} reservation of "
                f"{', '.join(self.names)} was taken over; stopping"
            )


def pid_alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    kind: str
    locator: str
    pg_database: str | None
    catalog_database_id: str | None
    created_at: str
    updated_at: str
    project_id: str = DEFAULT_PROJECT_ID


@dataclass(frozen=True)
class Run:
    id: str
    kind: str
    source_id: str | None
    status: str
    started_at: str | None
    finished_at: str | None
    error: str | None
    params: dict[str, Any]
    project_id: str = DEFAULT_PROJECT_ID


@dataclass(frozen=True)
class Step:
    run_id: str
    name: str
    status: str
    started_at: str | None
    finished_at: str | None
    detail: dict[str, Any]


@dataclass(frozen=True)
class Snapshot:
    """One persisted ontology (``ontology_snapshots`` row); ``model`` is the JSON of
    :meth:`ontology.ontology.model.MergedOntology.to_dict` (None when not loaded)."""

    revision: int
    created_at: str
    run_id: str
    sources: list[dict[str, Any]]
    counts: dict[str, Any]
    model: dict[str, Any] | None = None
    project_id: str = DEFAULT_PROJECT_ID
    #: who started the run that made it (name, user id), the published revision at the time
    #: (None: approval was off) and when/by whom it first became the published one
    created_by: str | None = None
    created_by_user_id: str | None = None
    base_revision: int | None = None
    published_at: str | None = None
    published_by: str | None = None


@dataclass(frozen=True)
class Project:
    """One project (schema v8): its own sources, runs, revisions, review decisions, agent
    tokens, playground and leases. ``archived_at`` set = hidden from default listings."""

    id: str
    slug: str
    name: str
    description: str
    created_at: str
    archived_at: str | None
    #: publish approval (schema v20): 1 = consumers read ``published_revision``
    publish_approval: int = 0
    published_revision: int | None = None

    @property
    def archived(self) -> bool:
        return bool(self.archived_at)


class ProjectNotFound(LookupError):
    """No project with that id or slug."""


class ApprovalUnchanged(ValueError):
    """``set_publish_approval``: the project was already in the requested state (another
    request switched it first); nothing was written."""


class ProjectNotArchived(ValueError):
    """The project to delete is not archived (it was unarchived meanwhile)."""


def validate_slug(slug: str) -> str:
    if isinstance(slug, str) and SLUG_RE.fullmatch(slug) and RESERVED_SLUG_RE.fullmatch(slug):
        raise ValueError(
            f"project slug {slug!r} is reserved: 'r' followed by digits names a legacy "
            "export folder; choose another slug"
        )
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        raise ValueError(
            f"invalid project slug {str(slug)[:40]!r}: 2-24 characters, lower-case letters, "
            "digits and '-', starting with a letter"
        )
    return slug


def validate_new_slug(slug: str) -> str:
    """:func:`validate_slug` for a slug a project is about to take (create, or a rename
    to a different slug): additionally no ``--`` and no trailing ``-``. A project slug
    goes into its source database names as ``ontology_src_<slug_>__<name>`` (``-``
    becomes ``_``), so ``--`` or a trailing ``-`` would collide with a source name that
    holds ``__`` (docs/INVARIANTS.md #1). Existing rows are never re-validated."""
    validate_slug(slug)
    if "--" in slug or slug.endswith("-"):
        raise ValueError(
            f"invalid project slug {slug!r}: no '--' and it must not end with '-' (the slug "
            "goes into the project's database names)"
        )
    return slug


def _project(row: sqlite3.Row) -> Project:
    return Project(**{k: row[k] for k in row.keys() if k != "rowid"})


def _snapshot(row: sqlite3.Row, model: dict[str, Any] | None) -> Snapshot:
    return Snapshot(
        revision=int(row["revision"]),
        created_at=row["created_at"],
        run_id=row["run_id"],
        sources=json.loads(row["sources_json"] or "[]"),
        counts=json.loads(row["counts_json"] or "{}"),
        model=model,
        project_id=row["project_id"],
        created_by=row["created_by"],
        created_by_user_id=row["created_by_user_id"],
        base_revision=row["base_revision"],
        published_at=row["published_at"],
        published_by=row["published_by"],
    )


def _source(row: sqlite3.Row) -> Source:
    return Source(**{k: row[k] for k in row.keys()})


#: ``runs`` columns that are not :class:`Run` fields (``params_json`` is read separately;
#: ``rowid`` is the Postgres insertion-order column; the rest is shared-mode state read
#: through :meth:`Store.run_state`).
_RUN_EXTRA_COLUMNS = ("params_json", "rowid", "owner", "heartbeat_at", "cancel_requested")


def _run(row: sqlite3.Row) -> Run:
    # ``rowid`` (the Postgres baseline's insertion-order column) is not a Run field
    data = {k: row[k] for k in row.keys() if k not in _RUN_EXTRA_COLUMNS}
    return Run(**data, params=json.loads(row["params_json"] or "{}"))


def _step(row: sqlite3.Row) -> Step:
    return Step(
        run_id=row["run_id"],
        name=row["name"],
        status=row["status"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        detail=json.loads(row["detail_json"] or "{}"),
    )


#: The directory of :attr:`Store.path` on Postgres: it does not exist, so ``sqlite3.connect``
#: or ``open`` on it fails instead of leaving an empty file behind.
NO_FILE_ROOT = Path("/nonexistent/ontology-postgres-store")


class Store(SharedState):
    """Thin typed wrapper. Opens a short-lived connection per call (safe across threads);
    inside :meth:`session` a thread reuses its connections (still a transaction per call)."""

    def __init__(
        self,
        path: Path,
        *,
        default_project_slug: str | None = None,
        backend: Backend | None = None,
    ) -> None:
        """Open (and migrate) the store. *default_project_slug* = the workspace name
        (``Settings.workspace``): the first open that passes it gives the default project
        that slug (slugified, :func:`project_slug_from_workspace`) and the workspace name
        as its display name, once; later opens and user renames are never overridden."""
        self.path = Path(path)
        #: Who holds a lease taken through this instance (``<host>:<pid>:<start uuid>``).
        self.owner_id = PROCESS_OWNER
        if isinstance(backend, PostgresBackend):
            self._backend: Backend = backend
            # nominal: there is no file, and opening this path as one fails loudly (never
            # creates a stray file named after the store in the working directory)
            self.path = NO_FILE_ROOT / f"postgres:{backend.schema}"
            self.migrate()
        else:
            self._backend = backend or SqliteBackend(self.path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.migrate()
            # The store can hold external DB credentials (database sources): owner-only.
            os.chmod(self.path, 0o600)
        self.default_project_id = self._read_default_project_id()
        if default_project_slug:
            self._settle_default_slug(default_project_slug)

    @classmethod
    def for_home(
        cls,
        home: Path,
        *,
        default_project_slug: str | None = None,
        backend: Backend | None = None,
    ) -> Store:
        return cls(home_db_path(home), default_project_slug=default_project_slug, backend=backend)

    @classmethod
    def for_settings(cls, settings: Settings) -> Store:
        """The store ``ONTOLOGY_STORE`` selects (SQLite in ``settings.home`` by default)."""
        path = home_db_path(settings.home)
        return cls(
            path,
            default_project_slug=settings.workspace,
            backend=backend_for(settings, path),
        )

    @staticmethod
    def exists_for_settings(settings: Settings) -> bool:
        """Is there a store to open (never creates one): the SQLite file, or the Postgres
        store schema with its baseline."""
        path = home_db_path(settings.home)
        backend = backend_for(settings, path)
        if isinstance(backend, PostgresBackend):
            return backend.exists()
        return path.is_file()

    def _read_default_project_id(self) -> str:
        try:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT value FROM store_meta WHERE key = ?", (META_DEFAULT_PROJECT,)
                ).fetchone()
        except MissingObject:  # a store held below v8 (tests)
            return DEFAULT_PROJECT_ID
        return str(row[0]) if row else DEFAULT_PROJECT_ID

    def _settle_default_slug(self, workspace: str) -> None:
        slug = project_slug_from_workspace(workspace)
        with self._immediate() as conn:
            if not conn.execute(
                "SELECT 1 FROM store_meta WHERE key = ?", (META_SLUG_PENDING,)
            ).fetchone():
                return
            taken = conn.execute(
                "SELECT 1 FROM projects WHERE slug = ? AND id != ?",
                (slug, self.default_project_id),
            ).fetchone()
            if not taken:
                conn.execute(
                    "UPDATE projects SET slug = ?, name = ? WHERE id = ?",
                    (slug, workspace.strip()[:200] or slug, self.default_project_id),
                )
            conn.execute("DELETE FROM store_meta WHERE key = ?", (META_SLUG_PENDING,))

    def get_meta(self, key: str) -> str | None:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM store_meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO store_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def _pid(self, project_id: str | None) -> str:
        return project_id or self.default_project_id

    # --- projects -------------------------------------------------------------

    def project(self, ref: str | None = None) -> ProjectStore:
        """The project-scoped view of *ref* (an id or a slug; None = the default project).
        Raises :class:`ProjectNotFound`. Archived projects are still returned."""
        found = self.get_project(ref) if ref else self.default_project()
        if found is None:
            raise ProjectNotFound(f"unknown project {str(ref)[:80]!r}")
        return ProjectStore(self, found)

    def default_project(self) -> Project:
        found = self.get_project(self.default_project_id)
        assert found is not None, "the default project row is missing"
        return found

    def get_project(self, ref: str) -> Project | None:
        """The project whose id or slug is *ref*."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE id = ? OR slug = ? ORDER BY id = ? DESC LIMIT 1",
                (ref, ref, ref),
            ).fetchone()
        return _project(row) if row else None

    def list_projects(self, *, include_archived: bool = False) -> list[Project]:
        """Projects, the default one first, then by creation."""
        sql = "SELECT * FROM projects"
        if not include_archived:
            sql += " WHERE archived_at IS NULL"
        sql += " ORDER BY id != ?, created_at, rowid"
        with self._conn() as conn:
            rows = conn.execute(sql, (self.default_project_id,)).fetchall()
        return [_project(r) for r in rows]

    def create_project(
        self, slug: str, *, name: str | None = None, description: str = ""
    ) -> ProjectStore:
        validate_new_slug(slug)
        project_id = "prj_" + uuid.uuid4().hex[:12]
        try:
            with self._conn() as conn:
                conn.execute(
                    "INSERT INTO projects (id, slug, name, description, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (project_id, slug, (name or slug).strip() or slug, description, now_iso()),
                )
        except IntegrityError as exc:
            raise ValueError(f"project {slug!r} already exists") from exc
        return self.project(project_id)

    def _require_project(self, ref: str) -> Project:
        found = self.get_project(ref)
        if found is None:
            raise ProjectNotFound(f"unknown project {str(ref)[:80]!r}")
        return found

    def rename_project(
        self,
        ref: str,
        *,
        name: str | None = None,
        slug: str | None = None,
        description: str | None = None,
    ) -> Project:
        """Change a project's display name, slug and/or description. A new slug follows
        :func:`validate_new_slug`; resending the unchanged slug is not a change."""
        current = self._require_project(ref)
        if slug is not None:
            (validate_slug if slug == current.slug else validate_new_slug)(slug)
        if name is not None and not name.strip():
            raise ValueError("a project name cannot be empty")
        try:
            with self._conn() as conn:
                conn.execute(
                    "UPDATE projects SET slug = ?, name = ?, description = ? WHERE id = ?",
                    (
                        slug if slug is not None else current.slug,
                        name.strip() if name is not None else current.name,
                        description if description is not None else current.description,
                        current.id,
                    ),
                )
                if slug is not None and current.id == self.default_project_id:
                    conn.execute("DELETE FROM store_meta WHERE key = ?", (META_SLUG_PENDING,))
        except IntegrityError as exc:
            raise ValueError(f"project {slug!r} already exists") from exc
        return self._require_project(current.id)

    def archive_project(self, ref: str) -> Project:
        """Hide a project from default listings (its data stays). The default project
        cannot be archived."""
        current = self._require_project(ref)
        if current.id == self.default_project_id:
            raise ValueError("the default project cannot be archived")
        if not current.archived_at:
            with self._conn() as conn:
                conn.execute(
                    "UPDATE projects SET archived_at = ? WHERE id = ?", (now_iso(), current.id)
                )
        return self._require_project(current.id)

    def unarchive_project(self, ref: str) -> Project:
        current = self._require_project(ref)
        with self._conn() as conn:
            conn.execute("UPDATE projects SET archived_at = NULL WHERE id = ?", (current.id,))
        return self._require_project(current.id)

    def delete_project(self, ref: str) -> dict[str, int]:
        """Delete the project *ref* (an id or a slug) and every row of it, in one
        transaction: its sources still registered (with their documents, chunks,
        concepts, ...), runs and their steps -- project-wide runs too --, snapshots,
        review decisions, agent tokens with their calls and proposals, playground
        conversations, index and checks, the evaluation set with its runs and results,
        leases, memberships and the unused v10 tables (:data:`PROJECT_DELETE_TABLES`). The
        audit log keeps its rows. The default project cannot be deleted.

        Only the store: the caller removes the sources' backend state first
        (``remove_source``) and the project's files afterwards. Returns the counts
        ``{"sources", "revisions", "runs"}`` this call deleted. (The parameter is not
        named ``project_id``: a :class:`ProjectStore` must never forward its own id.)"""
        current = self._require_project(ref)
        if current.id == self.default_project_id:
            raise ValueError("the default project cannot be deleted")
        pid = current.id
        counts: dict[str, int] = {}
        with self._immediate() as conn:
            row = conn.execute("SELECT archived_at FROM projects WHERE id = ?", (pid,)).fetchone()
            if row is None:
                raise ProjectNotFound(f"unknown project {str(ref)[:80]!r}")
            if row[0] is None:  # unarchived since the caller looked: refuse, delete nothing
                raise ProjectNotArchived(f"project {current.slug!r} is not archived")
            conn.execute(
                "DELETE FROM eval_results WHERE run_id IN "
                "(SELECT id FROM eval_runs WHERE project_id = ?)",
                (pid,),
            )
            conn.execute(
                "DELETE FROM agent_calls WHERE token_id IN "
                "(SELECT id FROM agent_tokens WHERE project_id = ?)",
                (pid,),
            )
            # run_logs.run_id has no foreign key either: the logs of the project's runs
            conn.execute(
                "DELETE FROM run_logs WHERE run_id IN (SELECT id FROM runs WHERE project_id = ?)",
                (pid,),
            )
            # steps.run_id has no foreign key: the steps of every run of the project
            conn.execute(
                "DELETE FROM steps WHERE run_id IN (SELECT id FROM runs WHERE project_id = ?)",
                (pid,),
            )
            for table in PROJECT_DELETE_TABLES:
                cur = conn.execute(f"DELETE FROM {table} WHERE project_id = ?", (pid,))
                counts[table] = cur.rowcount
            conn.execute("DELETE FROM projects WHERE id = ?", (pid,))
        return {
            "sources": counts["sources"],
            "revisions": counts["ontology_snapshots"],
            "runs": counts["runs"],
        }

    def project_delete_impact(self, ref: str) -> dict[str, int]:
        """Row counts of the project *ref* (an id or a slug) that :meth:`delete_project`
        would remove, keyed as :data:`PROJECT_IMPACT_TABLES`. Reads only. (The parameter is
        not named ``project_id``, as in :meth:`delete_project`.)"""
        pid = self._require_project(ref).id
        with self._conn() as conn:
            return {
                key: int(
                    conn.execute(
                        f"SELECT count(*) FROM {table} WHERE project_id = ?", (pid,)
                    ).fetchone()[0]
                )
                for key, table in PROJECT_IMPACT_TABLES.items()
            }

    # --- connections ----------------------------------------------------------

    def _session_state(self) -> _SessionState | None:
        """This thread's open :meth:`session` (None outside one)."""
        local = self.__dict__.get("_sessions")
        state = getattr(local, "state", None) if local is not None else None
        return state if state is not None and state.depth > 0 else None

    @contextmanager
    def session(self) -> Iterator[Store]:
        """Reuse this thread's store connections for the ``with`` body (a job that makes
        thousands of store calls; opening a connection per call dominates it).

        Only the connection is shared, never a transaction: every call still runs in its
        own transaction and commits (or rolls back) when it returns, exactly as outside a
        session, so other processes see each write at once and no lock is held between
        calls. A call made while another call's connection is still open (nesting) gets
        a connection of its own, as before; a connection that saw a SQLite error is
        closed and replaced. Re-entrant; other threads are unaffected."""
        local = self.__dict__.get("_sessions")
        if local is None:
            local = self.__dict__.setdefault("_sessions", threading.local())
        state = getattr(local, "state", None)
        if state is None:
            state = local.state = _SessionState()
        state.depth += 1
        try:
            yield self
        finally:
            state.depth -= 1
            if state.depth == 0:
                state.close_all()

    @contextmanager
    def _conn(self) -> Iterator[Any]:
        with self._backend.conn(self._session_state()) as conn:
            yield conn

    @contextmanager
    def _immediate(self) -> Iterator[Any]:
        """A connection inside a write transaction taken up front (SQLite ``BEGIN
        IMMEDIATE``, Postgres a transaction holding the store-wide advisory lock):
        check-then-write sequences in it are atomic across threads and processes."""
        with self._backend.immediate(self._session_state()) as conn:
            yield conn

    # --- schema ---------------------------------------------------------------

    def schema_version(self) -> int:
        with self._conn() as conn:
            row = conn.execute("SELECT max(version) FROM schema_version").fetchone()
        return int(row[0] or 0)

    def migrate(self) -> int:
        """Apply the pending :data:`MIGRATIONS`, each in its own explicit transaction.

        ``sqlite3``'s implicit transactions do not cover DDL, so a crash between a
        migration's statements and its ``schema_version`` row used to leave a half-applied
        schema that the retry could not re-apply (``duplicate column``). Here every
        migration runs between ``BEGIN IMMEDIATE`` and ``COMMIT`` (SQLite DDL is
        transactional) and the write lock taken by ``BEGIN IMMEDIATE`` serialises
        concurrent migrators, which re-read the version inside the transaction.
        """
        if isinstance(self._backend, PostgresBackend):
            return self._backend.migrate_baseline(
                default_project_id=DEFAULT_PROJECT_ID, now=now_iso()
            )
        conn = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
        try:
            conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            # table rebuilds (v8) must not cascade or check references mid-copy; the
            # pragma is a no-op inside a transaction, so it is set before any BEGIN
            conn.execute("PRAGMA foreign_keys=OFF")
            _ensure_wal(conn)
            current = 0
            while True:
                _retry_locked(lambda: conn.execute("BEGIN IMMEDIATE"), conn, "migration")
                try:
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS schema_version "
                        "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
                    )
                    current = (
                        conn.execute("SELECT max(version) FROM schema_version").fetchone()[0] or 0
                    )
                    pending = [(v, sql) for v, sql in MIGRATIONS if v > current]
                    if not pending:
                        _ensure_indexes(conn, current)
                        conn.execute("COMMIT")
                        return current
                    version, sql = pending[0]
                    if callable(sql):
                        sql(conn)
                    else:
                        for statement in (s.strip() for s in sql.split(";")):
                            if statement:
                                conn.execute(statement)
                    conn.execute(
                        "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                        (version, now_iso()),
                    )
                    conn.execute("COMMIT")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
        finally:
            conn.close()

    # --- sources --------------------------------------------------------------

    # Methods with a ``project_id`` keyword: None means the default project. Callers that
    # leave it out are deprecated (they predate projects); use :meth:`project` instead.

    def add_source(
        self,
        *,
        name: str,
        kind: SourceKind,
        locator: str,
        pg_database: str | None = None,
        project_id: str | None = None,
    ) -> Source:
        """Register a source in the project (names are unique per project)."""
        ts = now_iso()
        source_id = uuid.uuid4().hex
        pid = self._pid(project_id)
        try:
            with self._conn() as conn:
                conn.execute(
                    "INSERT INTO sources (id, name, kind, locator, pg_database, "
                    "catalog_database_id, created_at, updated_at, project_id) "
                    "VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?)",
                    (source_id, name, kind, locator, pg_database, ts, ts, pid),
                )
        except IntegrityError as exc:
            if not is_unique_violation(exc):
                raise
            raise ValueError(f"source {name!r} already exists") from exc
        return self.get_source(name, project_id=pid)  # type: ignore[return-value]

    def get_source(self, name: str, *, project_id: str | None = None) -> Source | None:
        """The source named *name* in the project (deprecated without *project_id*)."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM sources WHERE project_id = ? AND name = ?",
                (self._pid(project_id), name),
            ).fetchone()
        return _source(row) if row else None

    def get_source_by_id(self, source_id: str) -> Source | None:
        """The source with id *source_id* in any project (ids are store-wide); check its
        ``project_id``, or use :meth:`ProjectStore.get_source_by_id`."""
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        return _source(row) if row else None

    def list_sources(self, *, project_id: str | None = None) -> list[Source]:
        """The project's sources by name (deprecated without *project_id*)."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM sources WHERE project_id = ? ORDER BY name",
                (self._pid(project_id),),
            ).fetchall()
        return [_source(r) for r in rows]

    def list_all_sources(self) -> list[Source]:
        """Every project's sources (administration only)."""
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM sources ORDER BY project_id, name").fetchall()
        return [_source(r) for r in rows]

    def set_locator(self, source_id: str, locator: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE sources SET locator = ?, updated_at = ? WHERE id = ?",
                (locator, now_iso(), source_id),
            )

    def set_catalog_database_id(self, source_id: str, catalog_database_id: str | None) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE sources SET catalog_database_id = ?, updated_at = ? WHERE id = ?",
                (catalog_database_id, now_iso(), source_id),
            )

    def delete_source(self, source_id: str) -> None:
        """Delete a source together with its runs and their steps (documents, chunks,
        concepts, relations and evidence go with it through ON DELETE CASCADE)."""
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM steps WHERE run_id IN (SELECT id FROM runs WHERE source_id = ?)",
                (source_id,),
            )
            conn.execute("DELETE FROM runs WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))

    def get_file_manifest(self, source_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT manifest_json FROM file_manifests WHERE source_id = ?", (source_id,)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def set_file_manifest(self, source_id: str, manifest: dict[str, Any]) -> str:
        """Store the manifest of a successful load; returns its stamp (``updated_at``), which
        identifies that load (a source profile is stamped with it, see
        :meth:`stamp_source_profile`)."""
        stamp = now_iso()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO file_manifests (source_id, manifest_json, updated_at) "
                "VALUES (?, ?, ?) ON CONFLICT (source_id) DO UPDATE SET "
                "manifest_json = excluded.manifest_json, updated_at = excluded.updated_at",
                (source_id, json.dumps(manifest, ensure_ascii=False), stamp),
            )
        return stamp

    def get_file_manifest_stamp(self, source_id: str) -> str | None:
        """The stamp of the source's latest successful load, or ``None`` without one."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT updated_at FROM file_manifests WHERE source_id = ?", (source_id,)
            ).fetchone()
        return row["updated_at"] if row else None

    def stamp_source_profile(self, source_id: str, stamp: str | None) -> None:
        """Record in the stored lineage (``load_key``) which load the profile came from."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT lineage_json FROM source_profiles WHERE source_id = ?", (source_id,)
            ).fetchone()
            if row is None:
                return
            lineage = json.loads(row["lineage_json"]) if row["lineage_json"] else {}
            lineage["load_key"] = stamp
            conn.execute(
                "UPDATE source_profiles SET lineage_json = ? WHERE source_id = ?",
                (json.dumps(lineage, ensure_ascii=False), source_id),
            )

    def get_source_profile(self, source_id: str) -> dict[str, Any] | None:
        """The stored ``{"profile", "lineage", "profiled_at"}`` of a source, or ``None``."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM source_profiles WHERE source_id = ?", (source_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "profile": json.loads(row["profile_json"]) if row["profile_json"] else None,
            "lineage": json.loads(row["lineage_json"]) if row["lineage_json"] else None,
            "profiled_at": row["profiled_at"],
        }

    def set_source_profile(
        self, source_id: str, profile: dict[str, Any] | None, lineage: dict[str, Any] | None
    ) -> None:
        """Store (overwrite) the profile and lineage of a source."""
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO source_profiles (source_id, profile_json, lineage_json, "
                "profiled_at) VALUES (?, ?, ?, ?) ON CONFLICT (source_id) DO UPDATE SET "
                "profile_json = excluded.profile_json, lineage_json = excluded.lineage_json, "
                "profiled_at = excluded.profiled_at",
                (
                    source_id,
                    None if profile is None else json.dumps(profile, ensure_ascii=False),
                    None if lineage is None else json.dumps(lineage, ensure_ascii=False),
                    now_iso(),
                ),
            )

    def get_source_grade(self, source_id: str) -> dict[str, Any] | None:
        """The detected and confirmed grade of a source, or ``None`` without a row."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM source_grades WHERE source_id = ?", (source_id,)
            ).fetchone()
        return _grade_row(row) if row else None

    def set_detected_grade(self, source_id: str, grade: str, findings: dict[str, Any]) -> None:
        """Record the grade detected at build time; a confirmed grade is left untouched."""
        if not grades.valid(grade):
            raise ValueError(f"invalid grade {grade!r}")
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO source_grades (source_id, detected_grade, findings_json, "
                "detected_at) VALUES (?, ?, ?, ?) ON CONFLICT (source_id) DO UPDATE SET "
                "detected_grade = excluded.detected_grade, "
                "findings_json = excluded.findings_json, detected_at = excluded.detected_at",
                (source_id, grade, json.dumps(findings, ensure_ascii=False), now_iso()),
            )

    def set_detection_incomplete(self, source_id: str, reason: str) -> None:
        """Record that the last check could not finish (*reason*: ``failed``, ``not_read`` or
        ``empty``): no detected grade, so an older one does not stand. A confirmed grade is
        left untouched."""
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO source_grades (source_id, detected_grade, findings_json, "
                "detected_at) VALUES (?, NULL, ?, ?) ON CONFLICT (source_id) DO UPDATE SET "
                "detected_grade = NULL, findings_json = excluded.findings_json, "
                "detected_at = excluded.detected_at",
                (source_id, json.dumps({"incomplete": reason}), now_iso()),
            )

    def confirm_source_grades(
        self, grades_by_source: dict[str, str], *, by: str
    ) -> dict[str, str | None]:
        """Confirm grades in one transaction; returns each source's previous confirmed grade."""
        for grade in grades_by_source.values():
            if not grades.valid(grade):
                raise ValueError(f"invalid grade {grade!r}")
        previous: dict[str, str | None] = {}
        if not grades_by_source:
            return previous
        ts = now_iso()
        with self._immediate() as conn:
            for source_id, grade in grades_by_source.items():
                row = conn.execute(
                    "SELECT confirmed_grade FROM source_grades WHERE source_id = ?",
                    (source_id,),
                ).fetchone()
                previous[source_id] = row[0] if row else None
                conn.execute(
                    "INSERT INTO source_grades (source_id, confirmed_grade, confirmed_by, "
                    "confirmed_at) VALUES (?, ?, ?, ?) ON CONFLICT (source_id) DO UPDATE SET "
                    "confirmed_grade = excluded.confirmed_grade, "
                    "confirmed_by = excluded.confirmed_by, "
                    "confirmed_at = excluded.confirmed_at",
                    (source_id, grade, by, ts),
                )
        return previous

    def list_source_grades(self, *, project_id: str | None = None) -> dict[str, dict[str, Any]]:
        """``source_id -> grade row`` for the project's sources that have one."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT g.* FROM source_grades g JOIN sources s ON s.id = g.source_id "
                "WHERE s.project_id = ? ORDER BY g.source_id",
                (self._pid(project_id),),
            ).fetchall()
        return {r["source_id"]: _grade_row(r) for r in rows}

    def _semantic_row(self, source_id: str) -> sqlite3.Row | None:
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM semantic_baselines WHERE source_id = ?", (source_id,)
            ).fetchone()

    def get_semantic_baseline(self, source_id: str) -> dict[str, Any] | None:
        row = self._semantic_row(source_id)
        return json.loads(row["baseline_json"]) if row and row["baseline_json"] else None

    def get_pending_invalidation(self, source_id: str) -> dict[str, Any] | None:
        row = self._semantic_row(source_id)
        return json.loads(row["pending_json"]) if row and row["pending_json"] else None

    def _set_semantic(self, source_id: str, column: str, value: Any) -> None:
        payload = None if value is None else json.dumps(value, ensure_ascii=False)
        with self._conn() as conn:
            conn.execute(
                f"INSERT INTO semantic_baselines (source_id, {column}, updated_at) "
                f"VALUES (?, ?, ?) ON CONFLICT (source_id) DO UPDATE SET "
                f"{column} = excluded.{column}, updated_at = excluded.updated_at",
                (source_id, payload, now_iso()),
            )

    def set_semantic_baseline(self, source_id: str, baseline: dict[str, Any]) -> None:
        self._set_semantic(source_id, "baseline_json", baseline)

    def set_pending_invalidation(self, source_id: str, pending: dict[str, Any] | None) -> None:
        self._set_semantic(source_id, "pending_json", pending)

    # --- runs -----------------------------------------------------------------

    def create_run(
        self,
        *,
        kind: str,
        source_id: str | None,
        params: dict[str, Any] | None = None,
        status: RunStatus = "running",
        project_id: str | None = None,
    ) -> Run:
        """A new run. A run of a source belongs to the source's project (*project_id*, when
        given, must match it); a project-wide run to *project_id* (deprecated: None = the
        default project)."""
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
        pid = self._pid(project_id)
        if source_id is not None:
            source = self.get_source_by_id(source_id)
            if source is not None:
                if project_id is not None and source.project_id != project_id:
                    raise ValueError(f"source {source.name!r} belongs to another project")
                pid = source.project_id
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO runs (id, kind, source_id, status, started_at, params_json, "
                "project_id" + (", owner, heartbeat_at" if self.shared else "") + ") VALUES "
                "(?, ?, ?, ?, ?, ?, ?" + (f", ?, {DB_NOW_ISO}" if self.shared else "") + ")",
                (
                    run_id,
                    kind,
                    source_id,
                    status,
                    now_iso(),
                    json.dumps(params or {}, ensure_ascii=False, default=str),
                    pid,
                    *((self.owner_id,) if self.shared else ()),
                ),
            )
        if status in ACTIVE_RUN_STATUSES:
            self.track_run(run_id)
        return self.get_run(run_id)  # type: ignore[return-value]

    def get_run(self, run_id: str) -> Run | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return _run(row) if row else None

    def update_run(
        self,
        run_id: str,
        *,
        status: RunStatus,
        error: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> bool:
        """Set the run's status. Shared mode: an end (``succeeded``/``failed``/``cancelled``)
        applies only while this process still owns the run and it is active -- a zombie whose
        run was reaped or taken over changes nothing -- and a write to an active status is a
        resume, which takes the run over. True when it applied (always, with SQLite)."""
        finished = None if status in ACTIVE_RUN_STATUSES else now_iso()
        fenced = self.shared and status not in ACTIVE_RUN_STATUSES
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE runs SET status = ?, error = ?, finished_at = ? WHERE id = ?"
                + (" AND owner = ? AND status IN ('pending', 'running')" if fenced else ""),
                (status, error, finished, run_id, *((self.owner_id,) if fenced else ())),
            )
            applied = cur.rowcount > 0 or not fenced
            if applied and self.shared and status in ACTIVE_RUN_STATUSES:
                # a resumed run: this process owns it now, with a fresh heartbeat
                conn.execute(
                    f"UPDATE runs SET owner = ?, heartbeat_at = {DB_NOW_ISO}, "
                    "cancel_requested = 0 WHERE id = ?",
                    (self.owner_id, run_id),
                )
            if applied and params is not None:
                conn.execute(
                    "UPDATE runs SET params_json = ? WHERE id = ?",
                    (json.dumps(params, ensure_ascii=False, default=str), run_id),
                )
        if status in ACTIVE_RUN_STATUSES:
            self.track_run(run_id)
        else:
            self.untrack_run(run_id)
        return applied

    # --- ontology snapshots --------------------------------------------------------

    def save_snapshot(
        self,
        run_id: str,
        model: Any,
        *,
        sources: list[dict[str, Any]] | None = None,
        project_id: str | None = None,
        created_by: str | None = None,
        created_by_user_id: str | None = None,
        base_revision: int | None = None,
    ) -> int:
        """Persist *model* (a :class:`~ontology.ontology.model.MergedOntology`) as the
        project's next revision (``max + 1`` within the project, under the write lock) and
        return it. *sources* defaults to the model's source names. *created_by* /
        *created_by_user_id* name who started the run; *base_revision* is None, or (when the
        caller passes ``BASE_FROM_PROJECT``) the project's published revision while publish
        approval is on, read under the same lock."""
        data = model.to_dict()
        counts = model.counts()
        if sources is None:
            sources = [
                *({"name": n, "kind": "structured"} for n in model.structured_sources),
                *({"name": n, "kind": "documents"} for n in model.documents_sources),
            ]
        pid = self._pid(project_id)
        with self._immediate() as conn:
            if self.shared:  # the fence: a run reaped or taken over writes no snapshot
                held = conn.execute(
                    "SELECT owner, status FROM runs WHERE id = ?", (run_id,)
                ).fetchone()
                if held is not None and (
                    held["owner"] not in (None, self.owner_id)
                    or held["status"] in ("failed", "cancelled")
                ):
                    raise RunFenced(
                        f"run {run_id} no longer belongs to this process "
                        f"(status {held['status']}): snapshot not written"
                    )
            revision = int(
                conn.execute(
                    "SELECT coalesce(max(revision), 0) + 1 FROM ontology_snapshots "
                    "WHERE project_id = ?",
                    (pid,),
                ).fetchone()[0]
            )
            if base_revision == BASE_FROM_PROJECT:
                row = conn.execute(
                    "SELECT publish_approval, published_revision FROM projects WHERE id = ?",
                    (pid,),
                ).fetchone()
                base_revision = (
                    row["published_revision"] if row and row["publish_approval"] else None
                )
            conn.execute(
                "INSERT INTO ontology_snapshots (project_id, revision, created_at, run_id, "
                "sources_json, counts_json, model_json, created_by, created_by_user_id, "
                "base_revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pid,
                    revision,
                    now_iso(),
                    run_id,
                    json.dumps(sources, ensure_ascii=False, default=str),
                    json.dumps(counts, ensure_ascii=False, default=str),
                    json.dumps(data, ensure_ascii=False, default=str),
                    created_by,
                    created_by_user_id,
                    base_revision,
                ),
            )
        return revision

    # --- publish approval (ontology/publishing.py holds the rules) -----------------------

    def get_publish_state(self, *, project_id: str | None = None) -> tuple[bool, int | None]:
        """``(publish_approval, published_revision)`` of the project, read fresh."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT publish_approval, published_revision FROM projects WHERE id = ?",
                (self._pid(project_id),),
            ).fetchone()
        if row is None:
            raise ProjectNotFound(f"unknown project {str(project_id)[:80]!r}")
        published = row["published_revision"]
        return bool(row["publish_approval"]), None if published is None else int(published)

    def set_publish_approval(
        self, enabled: bool, *, by: str, project_id: str | None = None
    ) -> int | None:
        """Switch publish approval on or off in one transaction. On: the published revision
        becomes the latest (None: no revision yet). Off: the pointer is cleared. Either way
        every revision without ``published_at`` is stamped (it was served while approval was
        off, or is served history now). Returns the published revision after the switch; raises
        :class:`ApprovalUnchanged` (nothing written) when it already is in that state."""
        pid = self._pid(project_id)
        with self._immediate() as conn:
            if conn.execute("SELECT 1 FROM projects WHERE id = ?", (pid,)).fetchone() is None:
                raise ProjectNotFound(f"unknown project {str(project_id)[:80]!r}")
            latest = conn.execute(
                "SELECT max(revision) FROM ontology_snapshots WHERE project_id = ?", (pid,)
            ).fetchone()[0]
            published = int(latest) if enabled and latest is not None else None
            changed = conn.execute(
                "UPDATE projects SET publish_approval = ?, published_revision = ? "
                "WHERE id = ? AND publish_approval = ?",
                (1 if enabled else 0, published, pid, 0 if enabled else 1),
            ).rowcount
            if not changed:
                raise ApprovalUnchanged(
                    "publish approval is already " + ("on" if enabled else "off")
                )
            conn.execute(
                "UPDATE ontology_snapshots SET published_at = ?, published_by = ? "
                "WHERE project_id = ? AND published_at IS NULL",
                (now_iso(), by, pid),
            )
        return published

    def set_published_revision(
        self,
        revision: int,
        *,
        expected: int | None,
        by: str,
        require_latest: bool = False,
        project_id: str | None = None,
    ) -> bool:
        """Compare-and-set the project's published revision to *revision* inside the write
        lock: False (nothing written) when approval is off, the published revision is no
        longer *expected* (None: nothing published), or (*require_latest*, a publish) the
        project has a revision newer than *revision*. Stamps ``published_at`` /
        ``published_by`` the first time a revision is published. Raises ``ValueError`` for
        a revision the project does not have."""
        pid = self._pid(project_id)
        with self._immediate() as conn:
            row = conn.execute(
                "SELECT publish_approval, published_revision FROM projects WHERE id = ?",
                (pid,),
            ).fetchone()
            if row is None:
                raise ProjectNotFound(f"unknown project {str(project_id)[:80]!r}")
            current = row["published_revision"]
            if not row["publish_approval"] or current != expected:
                return False
            if (
                conn.execute(
                    "SELECT 1 FROM ontology_snapshots WHERE project_id = ? AND revision = ?",
                    (pid, revision),
                ).fetchone()
                is None
            ):
                raise ValueError(f"unknown revision {revision}")
            if require_latest:
                latest = conn.execute(
                    "SELECT max(revision) FROM ontology_snapshots WHERE project_id = ?", (pid,)
                ).fetchone()[0]
                if latest != revision:
                    return False
            conn.execute("UPDATE projects SET published_revision = ? WHERE id = ?", (revision, pid))
            conn.execute(
                "UPDATE ontology_snapshots SET published_at = ?, published_by = ? "
                "WHERE project_id = ? AND revision = ? AND published_at IS NULL",
                (now_iso(), by, pid, revision),
            )
        return True

    def latest_snapshot(
        self, *, with_model: bool = True, project_id: str | None = None
    ) -> Snapshot | None:
        return self._snapshot(None, with_model, self._pid(project_id))

    def get_snapshot(
        self, revision: int, *, with_model: bool = True, project_id: str | None = None
    ) -> Snapshot | None:
        """The project's snapshot *revision* (deprecated without *project_id*)."""
        return self._snapshot(int(revision), with_model, self._pid(project_id))

    def latest_revision(self, *, project_id: str | None = None) -> int | None:
        """Revision of the project's newest snapshot (the cache key of derived views)."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT max(revision) FROM ontology_snapshots WHERE project_id = ?",
                (self._pid(project_id),),
            ).fetchone()
        return int(row[0]) if row and row[0] is not None else None

    def previous_revision(self, revision: int, *, project_id: str | None = None) -> int | None:
        """The project's newest revision older than *revision* (None: there is none)."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT max(revision) FROM ontology_snapshots "
                "WHERE project_id = ? AND revision < ?",
                (self._pid(project_id), revision),
            ).fetchone()
        return int(row[0]) if row and row[0] is not None else None

    def list_snapshots(self, limit: int = 50, *, project_id: str | None = None) -> list[Snapshot]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT project_id, revision, created_at, run_id, sources_json, counts_json, "
                "created_by, created_by_user_id, base_revision, published_at, published_by "
                "FROM ontology_snapshots WHERE project_id = ? ORDER BY revision DESC LIMIT ?",
                (self._pid(project_id), limit),
            ).fetchall()
        return [_snapshot(r, None) for r in rows]

    def snapshot_stamp(self, *, project_id: str | None = None) -> tuple[int, int, str]:
        """``(count, max revision, max created_at)`` of the project's snapshots: changes
        whenever a snapshot is written or removed (one cheap aggregate, no JSON)."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT count(*), coalesce(max(revision), 0), coalesce(max(created_at), '') "
                "FROM ontology_snapshots WHERE project_id = ?",
                (self._pid(project_id),),
            ).fetchone()
        return int(row[0]), int(row[1]), str(row[2])

    def list_snapshot_sources(
        self, *, project_id: str | None = None
    ) -> list[tuple[str, list[dict[str, Any]]]]:
        """``(created_at, sources)`` of EVERY snapshot the project still holds, in one query
        and without the models (clearance reads them on each request)."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT created_at, sources_json FROM ontology_snapshots WHERE project_id = ? "
                "ORDER BY revision",
                (self._pid(project_id),),
            ).fetchall()
        return [(r["created_at"], json.loads(r["sources_json"] or "[]")) for r in rows]

    def _snapshot(self, revision: int | None, with_model: bool, pid: str) -> Snapshot | None:
        cols = (
            "project_id, revision, created_at, run_id, sources_json, counts_json, "
            "created_by, created_by_user_id, base_revision, published_at, published_by"
        ) + (", model_json" if with_model else "")
        sql = f"SELECT {cols} FROM ontology_snapshots WHERE project_id = ? "
        sql += "AND revision = ?" if revision is not None else "ORDER BY revision DESC LIMIT 1"
        args: tuple[Any, ...] = (pid, revision) if revision is not None else (pid,)
        with self._conn() as conn:
            row = conn.execute(sql, args).fetchone()
        if row is None:
            return None
        return _snapshot(row, json.loads(row["model_json"]) if with_model else None)

    def latest_run(self, source_id: str, kind: str | None = None) -> Run | None:
        sql = "SELECT * FROM runs WHERE source_id = ?"
        args: list[Any] = [source_id]
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        sql += " ORDER BY started_at DESC NULLS LAST, rowid DESC LIMIT 1"
        with self._conn() as conn:
            row = conn.execute(sql, args).fetchone()
        return _run(row) if row else None

    def active_runs(
        self, source_id: str | None = None, *, project_id: str | None = None
    ) -> list[Run]:
        """Pending/queued/running runs (of *source_id*); *project_id* None = every project."""
        sql = "SELECT * FROM runs WHERE status IN ('pending', 'queued', 'running')"
        args: list[Any] = []
        if source_id is not None:
            sql += " AND source_id = ?"
            args.append(source_id)
        if project_id is not None:
            sql += " AND project_id = ?"
            args.append(project_id)
        with self._conn() as conn:
            rows = conn.execute(sql + " ORDER BY started_at NULLS FIRST", args).fetchall()
        return [_run(r) for r in rows]

    def latest_project_run(self, kind: str, *, project_id: str | None = None) -> Run | None:
        """The project's newest project-wide run (no source) of *kind*, whatever its
        status."""
        sql = "SELECT * FROM runs WHERE project_id = ? AND kind = ? AND source_id IS NULL"
        sql += " ORDER BY started_at DESC NULLS LAST, rowid DESC LIMIT 1"
        with self._conn() as conn:
            row = conn.execute(sql, (self._pid(project_id), kind)).fetchone()
        return _run(row) if row is not None else None

    def list_runs(
        self, source_id: str | None = None, limit: int = 50, *, project_id: str | None = None
    ) -> list[Run]:
        """Newest runs first (of *source_id*); *project_id* None = every project."""
        sql = "SELECT * FROM runs WHERE 1 = 1"
        args: list[Any] = []
        if source_id is not None:
            sql += " AND source_id = ?"
            args.append(source_id)
        if project_id is not None:
            sql += " AND project_id = ?"
            args.append(project_id)
        sql += " ORDER BY started_at DESC NULLS LAST, rowid DESC LIMIT ?"
        args.append(limit)
        with self._conn() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [_run(r) for r in rows]

    # --- steps ----------------------------------------------------------------

    def start_step(self, run_id: str, name: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO steps (run_id, name, status, started_at, finished_at, detail_json) "
                "VALUES (?, ?, 'running', ?, NULL, '{}') "
                "ON CONFLICT (run_id, name) DO UPDATE SET status = 'running', "
                "started_at = excluded.started_at, finished_at = NULL, detail_json = '{}'",
                (run_id, name, now_iso()),
            )

    def finish_step(
        self,
        run_id: str,
        name: str,
        *,
        status: StepStatus,
        detail: dict[str, Any] | None = None,
        fenced: bool = True,
    ) -> bool:
        """Record a step's end. Shared mode: only the run's current owner, and only while the
        run is active, writes it (a step ``reap_run`` marked failed is not overwritten as
        succeeded by a zombie); *fenced=False* is for the reaper itself. True when written."""
        ts = now_iso()
        payload = json.dumps(detail or {}, ensure_ascii=False, default=str)
        upsert = (
            "ON CONFLICT (run_id, name) DO UPDATE SET status = excluded.status, "
            "finished_at = excluded.finished_at, detail_json = excluded.detail_json"
        )
        with self._conn() as conn:
            if self.shared and fenced:
                cur = conn.execute(
                    "INSERT INTO steps (run_id, name, status, started_at, finished_at, "
                    "detail_json) SELECT ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM runs "
                    "WHERE id = ? AND owner = ? AND status IN ('pending', 'running')) " + upsert,
                    (run_id, name, status, ts, ts, payload, run_id, self.owner_id),
                )
                return bool(cur.rowcount)
            conn.execute(
                "INSERT INTO steps (run_id, name, status, started_at, finished_at, detail_json) "
                "VALUES (?, ?, ?, ?, ?, ?) " + upsert,
                (run_id, name, status, ts, ts, payload),
            )
        return True

    def reset_steps(self, run_id: str, names: list[str]) -> None:
        """Mark *names* pending again (a resumed run invalidated them)."""
        owned = (
            " AND EXISTS (SELECT 1 FROM runs WHERE id = ? AND owner = ? "
            "AND status IN ('pending', 'running'))"
            if self.shared
            else ""
        )
        with self._conn() as conn:
            conn.executemany(
                "UPDATE steps SET status = 'pending', started_at = NULL, finished_at = NULL "
                "WHERE run_id = ? AND name = ?" + owned,
                [(run_id, n, *((run_id, self.owner_id) if self.shared else ())) for n in names],
            )

    def get_steps(self, run_id: str) -> list[Step]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM steps WHERE run_id = ? ORDER BY id", (run_id,)
            ).fetchall()
        return [_step(r) for r in rows]

    def last_succeeded_step(
        self, run_kind: str, prefix: str, detail_key: str, *, project_id: str | None = None
    ) -> Step | None:
        """The succeeded step named ``prefix*`` whose detail carries *detail_key*, from the
        project's newest run of *run_kind* that has one (the newest finished of that run's
        steps). No run-count cutoff: unrelated runs never hide it."""
        with self._conn() as conn:
            cur = conn.execute(
                "SELECT s.* FROM steps s JOIN runs r ON r.id = s.run_id "
                "WHERE r.project_id = ? AND r.kind = ? AND s.status = 'succeeded' "
                "AND substr(s.name, 1, ?) = ? "
                "ORDER BY r.started_at DESC NULLS LAST, r.rowid DESC, "
                "s.finished_at DESC NULLS LAST, s.id DESC",
                (self._pid(project_id), run_kind, len(prefix), prefix),
            )
            # the detail key is checked here, not with json_extract: one SQL text for
            # both dialects and the same "present and not null" rule
            for row in cur:
                try:
                    detail = json.loads(row["detail_json"] or "{}")
                except ValueError:
                    continue
                if isinstance(detail, dict) and detail.get(detail_key) is not None:
                    return _step(row)
        return None

    def succeeded_steps(self, run_id: str) -> set[str]:
        return {s.name for s in self.get_steps(run_id) if s.status == "succeeded"}

    # --- source leases --------------------------------------------------------

    def acquire_leases(
        self,
        names: list[str],
        operation: str,
        *,
        ttl: float = LEASE_TTL_S,
        project_id: str | None = None,
    ) -> str:
        """Reserve every source in *names* (of the project) for *operation*, all or nothing;
        return the lease token. Raises :class:`SourceBusy` while a lease's holder pid is
        alive (also past its expiry: a suspended or slow holder keeps exclusivity). Only a
        lease whose pid is gone is reclaimed."""
        token = uuid.uuid4().hex
        now = time.time()
        wanted = sorted(set(names))
        pid = self._pid(project_id)
        if self._backend.dialect == "postgres":
            return self._acquire_leases_db_clock(token, wanted, operation, ttl, pid)
        with self._immediate() as conn:
            for name in wanted:
                row = conn.execute(
                    "SELECT * FROM source_leases WHERE project_id = ? AND source_name = ?",
                    (pid, name),
                ).fetchone()
                if row is not None and pid_alive(row["pid"]):
                    raise SourceBusy(name, row["operation"], row["pid"])
            for name in wanted:
                conn.execute(
                    "INSERT INTO source_leases (project_id, source_name, token, operation, pid, "
                    "acquired_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (project_id, source_name) DO UPDATE SET "
                    "token = excluded.token, operation = excluded.operation, "
                    "pid = excluded.pid, acquired_at = excluded.acquired_at, "
                    "expires_at = excluded.expires_at",
                    (pid, name, token, operation, os.getpid(), now_iso(), now + ttl),
                )
        return token

    def _acquire_leases_db_clock(
        self, token: str, wanted: list[str], operation: str, ttl: float, pid: str
    ) -> str:
        """Postgres: a lease is live until ``expires_at``, judged by the database clock
        (``clock_timestamp()``: ``now()`` is the transaction's start, stale after a wait
        on the write lock). Only an expired lease can be taken over."""
        claim = operation.startswith("claim:")
        with self._immediate() as conn:
            # ONE decision, under the lock an enqueue and a claim_idle also take. A
            # project-wide claim (``*claim:workspace*``: rename, delete, unarchive) and every
            # other lease of the project exclude each other (a claim of another owner is a
            # guard of every non-claim lease but the global engine gate; the claim's own
            # operation takes its leases afterwards); a source claim waits for a
            # project-wide one; a claim waits for a queued or running run of the project; an
            # installation-wide claim (``claim_idle``) holds every other claim off
            guards = []
            for name in wanted:
                if claim and name == "*claim:workspace*":
                    guards.append("*workspace*")
                elif not claim and name != "*engine*":
                    guards.append("*claim:workspace*")
                elif claim and name != "*engine*":
                    guards.append("*claim:workspace*")
            if claim and "*engine*" not in wanted:
                row = conn.execute(
                    "SELECT source_name, operation, pid FROM source_leases WHERE "
                    "source_name = '*engine*' AND operation LIKE 'claim:%' AND "
                    "expires_at > extract(epoch FROM clock_timestamp()) LIMIT 1"
                ).fetchone()
                if row is not None:
                    raise SourceBusy(row["source_name"], row["operation"], row["pid"])
            if claim and "*claim:workspace*" in wanted:
                row = conn.execute(
                    "SELECT source_name, operation, pid FROM source_leases WHERE "
                    "project_id = ? AND source_name <> '*engine*' AND "
                    "expires_at > extract(epoch FROM clock_timestamp()) LIMIT 1",
                    (pid,),
                ).fetchone()
                if row is not None:
                    raise SourceBusy(row["source_name"], row["operation"], row["pid"])
            for name in [*wanted, *guards]:
                row = conn.execute(
                    "SELECT operation, pid, owner, expires_at > "
                    "extract(epoch FROM clock_timestamp()) AS live FROM source_leases "
                    "WHERE project_id = ? AND source_name = ?",
                    (pid, name),
                ).fetchone()
                if row is not None and row["live"]:
                    if (
                        name in guards
                        and name not in wanted
                        and not claim
                        and row["owner"] == self.owner_id
                        and row["operation"] == f"claim:{operation}"
                    ):
                        continue  # the claim this owner holds for this very operation
                    raise SourceBusy(name, row["operation"], row["pid"])
            if claim and "*engine*" not in wanted:
                active = conn.execute(
                    "SELECT kind FROM runs WHERE project_id = ? AND kind IN "
                    "('build', 'export', 'apply') AND status IN ('pending', 'queued', 'running') "
                    "LIMIT 1",
                    (pid,),
                ).fetchone()
                if active is not None:
                    raise SourceBusy("*runs*", active["kind"], 0)
            for name in wanted:
                conn.execute(
                    "INSERT INTO source_leases (project_id, source_name, token, operation, "
                    "pid, acquired_at, expires_at, owner) VALUES (?, ?, ?, ?, ?, ?, "
                    "extract(epoch FROM clock_timestamp()) + ?, ?) "
                    "ON CONFLICT (project_id, source_name) DO UPDATE SET "
                    "token = excluded.token, operation = excluded.operation, "
                    "pid = excluded.pid, acquired_at = excluded.acquired_at, "
                    "expires_at = excluded.expires_at, owner = excluded.owner",
                    (pid, name, token, operation, os.getpid(), now_iso(), ttl, self.owner_id),
                )
        return token

    def heartbeat_lease(self, token: str, *, ttl: float = LEASE_TTL_S) -> bool:
        """Extend the lease; False when it was lost (reclaimed by someone else)."""
        with self._conn() as conn:
            if self._backend.dialect == "postgres":
                cur = conn.execute(
                    "UPDATE source_leases SET expires_at = extract(epoch FROM clock_timestamp()) "
                    "+ ? WHERE token = ? AND owner = ?",
                    (ttl, token, self.owner_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE source_leases SET expires_at = ? WHERE token = ?",
                    (time.time() + ttl, token),
                )
        return cur.rowcount > 0

    def still_mine(self, lease: Lease) -> bool:
        """Fencing check, made before a step and before a snapshot is saved: does the
        store still list *lease* (this token, and on Postgres this owner) on every name it
        reserved? False once another owner took the lease over."""
        if self._backend.dialect != "postgres":
            return lease.owned()
        with self._conn() as conn:
            n = conn.execute(
                "SELECT count(*) FROM source_leases WHERE token = ? AND owner = ?",
                (lease.token, self.owner_id),
            ).fetchone()[0]
        if n != len(lease.names):
            lease.lost.set()
        return not lease.lost.is_set()

    def release_lease(self, token: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM source_leases WHERE token = ?", (token,))

    def lease_holder(self, name: str, *, project_id: str | None = None) -> dict[str, Any] | None:
        """The live lease on the project's source *name* (``operation``, ``pid``, ...)."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM source_leases WHERE project_id = ? AND source_name = ?",
                (self._pid(project_id), name),
            ).fetchone()
        if row is None:
            return None
        if self._backend.dialect == "postgres":
            with self._conn() as conn:
                live = conn.execute(
                    "SELECT expires_at > extract(epoch FROM clock_timestamp()) FROM "
                    "source_leases WHERE token = ?",
                    (row["token"],),
                ).fetchone()
            return dict(row) if live is not None and live[0] else None
        if not pid_alive(row["pid"]):
            return None
        return dict(row)

    @contextmanager
    def lease(
        self,
        names: list[str],
        operation: str,
        *,
        ttl: float = LEASE_TTL_S,
        project_id: str | None = None,
    ) -> Iterator[Lease]:
        """Hold the project's sources' lease for the ``with`` body, refreshed by a heartbeat
        thread. A failed heartbeat (the row is no longer ours) marks the :class:`Lease`
        lost; the holder checks it (:meth:`Lease.check`) before each step and stops."""
        token = self.acquire_leases(names, operation, ttl=ttl, project_id=project_id)
        stop = threading.Event()
        held = Lease(self, token, sorted(set(names)), operation, threading.Event())

        def beat() -> None:
            failures = 0
            while not stop.wait(ttl / 3):
                try:
                    if not self.heartbeat_lease(token, ttl=ttl):
                        held.lost.set()
                    if self.shared:
                        self.heartbeat_runs()
                    failures = 0
                except DatabaseError as exc:  # busy store: the next beat retries
                    failures += 1
                    logger.warning(
                        "heartbeat of the %s lease failed (%d in a row): %s",
                        operation,
                        failures,
                        type(exc).__name__,
                    )
                    if self.shared and failures >= HEARTBEAT_MAX_FAILURES:
                        # the owner cannot prove it is alive: stop at the next step
                        held.lost.set()

        thread = threading.Thread(target=beat, name=f"ontology-lease-{operation}", daemon=True)
        thread.start()
        try:
            yield held
        finally:
            stop.set()
            thread.join(timeout=5)
            self.release_lease(token)


def _grade_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "detected": row["detected_grade"],
        "findings": json.loads(row["findings_json"]) if row["findings_json"] else {},
        "detected_at": row["detected_at"],
        "confirmed": row["confirmed_grade"],
        "confirmed_by": row["confirmed_by"],
        "confirmed_at": row["confirmed_at"],
    }


@functools.cache
def _project_scoped_methods(cls: type) -> frozenset[str]:
    """The public methods of *cls* (a :class:`Store` class) that take ``project_id``."""
    out = set()
    for name, member in inspect.getmembers(cls, inspect.isfunction):
        if name.startswith("_"):
            continue
        if "project_id" in inspect.signature(member).parameters:
            out.add(name)
    return frozenset(out)


class ProjectStore:
    """A :class:`Store` seen through one project: every read and write is limited to it.

    Objects looked up by a store-wide id (a source, a run) come back only when they belong
    to the project; another project's id reads as missing. Calls go through the store's
    public methods with ``project_id``, so a subclass's hooks (``TrackingStore``) still
    see them.

    It stands in for a :class:`Store` wherever the engine takes one (build, export, apply,
    align, extract, the review/alignment/document stores): any other attribute is the
    store's own, and a store method with a ``project_id`` keyword gets this project's id
    (so a deprecated default-project call can never leak through). Store-wide id methods
    (steps, manifests, ``update_run``) pass through unchanged; ``default_project_id`` is
    this project's id, so the per-project tables (``DecisionStore(view)``,
    ``AgentTokens(view)``, ``PlaygroundStore(view)``) are scoped to it too."""

    def __init__(self, store: Store, project: Project) -> None:
        self.store = store
        self.project = project
        self.id = project.id

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") or name in ("store", "project", "id"):
            raise AttributeError(name)
        attr = getattr(self.store, name)
        if name in _project_scoped_methods(type(self.store)) and callable(attr):
            return functools.partial(attr, project_id=self.id)
        return attr

    def __repr__(self) -> str:
        return f"ProjectStore({self.project.slug!r}, {self.store.path})"

    @property
    def slug(self) -> str:
        return self.project.slug

    @property
    def name(self) -> str:
        """The project's display name (the ontology's name)."""
        return self.project.name

    @property
    def default_project_id(self) -> str:
        """This project's id (see the class docstring)."""
        return self.id

    @property
    def root(self) -> Store:
        """The whole store (administration and store-wide gates only)."""
        return self.store

    @property
    def is_default(self) -> bool:
        return self.id == self.store.default_project_id

    def delete_source(self, source_id: str) -> None:
        """Delete one of this project's sources (another project's id raises)."""
        if self.get_source_by_id(source_id) is None:
            raise ValueError("the source does not belong to this project")
        self.store.delete_source(source_id)

    def refresh(self) -> ProjectStore:
        """The same view with the project row read again (after a rename)."""
        return self.store.project(self.id)

    # --- sources ----------------------------------------------------------------------

    def add_source(
        self, *, name: str, kind: SourceKind, locator: str, pg_database: str | None = None
    ) -> Source:
        return self.store.add_source(
            name=name, kind=kind, locator=locator, pg_database=pg_database, project_id=self.id
        )

    def get_source(self, name: str) -> Source | None:
        return self.store.get_source(name, project_id=self.id)

    def get_source_by_id(self, source_id: str) -> Source | None:
        found = self.store.get_source_by_id(source_id)
        return found if found is not None and found.project_id == self.id else None

    def list_sources(self) -> list[Source]:
        return self.store.list_sources(project_id=self.id)

    # --- runs -------------------------------------------------------------------------

    def create_run(
        self,
        *,
        kind: str,
        source_id: str | None,
        params: dict[str, Any] | None = None,
        status: RunStatus = "running",
    ) -> Run:
        """A run in this project (a source of another project raises ValueError)."""
        return self.store.create_run(
            kind=kind, source_id=source_id, params=params, status=status, project_id=self.id
        )

    def get_run(self, run_id: str) -> Run | None:
        found = self.store.get_run(run_id)
        return found if found is not None and found.project_id == self.id else None

    def list_runs(self, source_id: str | None = None, limit: int = 50) -> list[Run]:
        return self.store.list_runs(source_id, limit, project_id=self.id)

    def active_runs(self, source_id: str | None = None) -> list[Run]:
        return self.store.active_runs(source_id, project_id=self.id)

    def latest_project_run(self, kind: str) -> Run | None:
        return self.store.latest_project_run(kind, project_id=self.id)

    def last_succeeded_step(self, run_kind: str, prefix: str, detail_key: str) -> Step | None:
        return self.store.last_succeeded_step(run_kind, prefix, detail_key, project_id=self.id)

    # --- snapshots --------------------------------------------------------------------

    def save_snapshot(
        self,
        run_id: str,
        model: Any,
        *,
        sources: list[dict[str, Any]] | None = None,
        created_by: str | None = None,
        created_by_user_id: str | None = None,
        base_revision: int | None = None,
    ) -> int:
        return self.store.save_snapshot(
            run_id,
            model,
            sources=sources,
            project_id=self.id,
            created_by=created_by,
            created_by_user_id=created_by_user_id,
            base_revision=base_revision,
        )

    def latest_snapshot(self, *, with_model: bool = True) -> Snapshot | None:
        return self.store.latest_snapshot(with_model=with_model, project_id=self.id)

    def get_snapshot(self, revision: int, *, with_model: bool = True) -> Snapshot | None:
        return self.store.get_snapshot(revision, with_model=with_model, project_id=self.id)

    def latest_revision(self) -> int | None:
        return self.store.latest_revision(project_id=self.id)

    def previous_revision(self, revision: int) -> int | None:
        return self.store.previous_revision(revision, project_id=self.id)

    def list_snapshots(self, limit: int = 50) -> list[Snapshot]:
        return self.store.list_snapshots(limit, project_id=self.id)

    def snapshot_stamp(self) -> tuple[int, int, str]:
        return self.store.snapshot_stamp(project_id=self.id)

    def list_snapshot_sources(self) -> list[tuple[str, list[dict[str, Any]]]]:
        return self.store.list_snapshot_sources(project_id=self.id)

    # --- leases -----------------------------------------------------------------------

    def acquire_leases(self, names: list[str], operation: str, *, ttl: float = LEASE_TTL_S) -> str:
        return self.store.acquire_leases(names, operation, ttl=ttl, project_id=self.id)

    def lease_holder(self, name: str) -> dict[str, Any] | None:
        return self.store.lease_holder(name, project_id=self.id)

    def lease(
        self, names: list[str], operation: str, *, ttl: float = LEASE_TTL_S
    ) -> contextlib.AbstractContextManager[Lease]:
        return self.store.lease(names, operation, ttl=ttl, project_id=self.id)

    # --- per-project tables kept in their own modules ---------------------------------

    def decisions(self) -> DecisionStore:
        """The project's :class:`~ontology.store.decisions.DecisionStore`."""
        from ontology.store.decisions import DecisionStore

        return DecisionStore(self.store, project_id=self.id)

    def agent_tokens(self) -> AgentTokens:
        """The project's :class:`~ontology.store.agent_tokens.AgentTokens`."""
        from ontology.store.agent_tokens import AgentTokens

        return AgentTokens(self.store, project_id=self.id)

    def agent_proposals(self) -> AgentProposals:
        """The project's :class:`~ontology.store.agent_proposals.AgentProposals`."""
        from ontology.store.agent_proposals import AgentProposals

        return AgentProposals(self.store, project_id=self.id)

    def confirmations(self) -> Confirmations:
        """The project's :class:`~ontology.store.confirmations.Confirmations`."""
        from ontology.store.confirmations import Confirmations

        return Confirmations(self.store, project_id=self.id)

    def evaluation(self) -> EvalStore:
        """The project's :class:`~ontology.store.evaluation.EvalStore`."""
        from ontology.store.evaluation import EvalStore

        return EvalStore(self.store, project_id=self.id)

    def playground(self) -> PlaygroundStore:
        """The project's :class:`~ontology.playground.store.PlaygroundStore`."""
        from ontology.playground.store import PlaygroundStore

        return PlaygroundStore(self.store, project_id=self.id)


def scoped(store: Store | ProjectStore, project: str | None = None) -> ProjectStore:
    """*store* as a :class:`ProjectStore`: a view stays itself (a *project* naming another
    project raises ValueError), a plain store gives the view of *project* (an id or a slug;
    None = the default project)."""
    if isinstance(store, ProjectStore):
        if project is not None and project not in (store.id, store.slug):
            raise ValueError(f"this view is of project {store.slug!r}, not {project!r}")
        return store
    return store.project(project)


def root_store(store: Store | ProjectStore) -> Store:
    """The whole :class:`Store` behind *store* (itself when it is one)."""
    return store.store if isinstance(store, ProjectStore) else store

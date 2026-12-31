# SPDX-License-Identifier: MIT
"""Who confirmed what: the ``human_verified`` mark of a concept, a Term or a relation.

The mark is separate from the trust status (:mod:`ontology.ontology.trust`): the status
says where a concept comes from and how far the model's reading holds, the mark says a
person looked at it. A Term is always ``table`` by status and can still carry the mark.

A subject is marked on two independent tracks (:mod:`ontology.store.confirmations`):

* the decision track: a review decision that confirms its concept was applied to the served
  revision (what the ``confirmed`` trust status already meant);
* the explicit track: the last explicit row of its history is a ``confirm``.

One person's row on one track never removes another person's mark on the other: an explicit
confirmation survives a later review decision and its undo, and taking an explicit
confirmation back leaves a decision's mark. Only a ``feedback`` revoke (a reviewer found the
evidence wrong) takes back whatever stands. When both tracks hold, the mark shown is the
one that is not stale, then the newer.

``stale``: the content the confirmation rested on (:func:`fingerprint`) is different now,
so it needs another look; a stale mark is shown as such and carries no weight.
``expert``: the person is the designated expert of the subject's area (its source).

An agent's proposal never marks anything: only the decision of the person who accepted it
does, with ``agent_assisted`` set.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from typing import Any

from ontology.ontology import trust
from ontology.ontology.model import MergedOntology, slug
from ontology.store.confirmations import Confirmation, Track, tracks

#: the actor of a request nobody signed in for (accounts off)
ANONYMOUS = "local"
#: actors that are not a person: never named, never a contributor or an expert (``cli``:
#: the server CLI without ``--as``)
NOBODY = frozenset({"", ANONYMOUS, "cli"})


def person_key(actor: str, ids: dict[str, str] | None = None) -> str:
    """The id a person is known by in what the API returns: their account id, else a hash
    of the sign-in name. Never the e-mail address (the member list is the owners')."""
    who = (actor or "").strip().lower()
    known = (ids or {}).get(who)
    return known or "p_" + hashlib.sha256(who.encode("utf-8")).hexdigest()[:16]


def display_name(actor: str, names: dict[str, str] | None = None) -> str | None:
    """How a person is shown: their name, else the part of the sign-in name before ``@``
    (never the whole address)."""
    who = (actor or "").strip().lower()
    return (names or {}).get(who) or who.split("@")[0] or None


# --- subjects ------------------------------------------------------------------------------


def kind_of(model: MergedOntology, local: str) -> str | None:
    """``term`` for a Term class, ``concept`` for a document class, individual or folded
    concept, None when *local* is none of them."""
    cls = model.classes.get(local)
    if cls is not None:
        return "term" if cls.source == "structured" else "concept"
    if local in model.individuals:
        return "concept"
    if any(m.concept_local == local for m in model.merges):
        return "concept"
    return None


def relations(model: MergedOntology) -> dict[str, dict[str, Any]]:
    """The relations the concept API lists, by id: ``{subject, object, label, predicate,
    owner, derived_from}``."""
    out: dict[str, dict[str, Any]] = {}
    for p in model.properties.values():
        if p.kind != "object" or p.source == "vocabulary":
            continue
        out[p.local] = {
            "subject": p.subject_node or p.domain,
            "object": p.object_node or p.range,
            "label": p.label,
            "predicate": p.predicate or p.source,
            "owner": p.owner,
            "derived_from": list(p.derived_from),
        }
    for a in model.axioms:
        if a.source != "document":
            continue
        out[f"ax-{a.subject}-{a.kind}-{a.object}"] = {
            "subject": a.subject,
            "object": a.object,
            "label": a.kind,
            "predicate": "is_a" if a.kind == "subclass_of" else a.kind,
            "owner": "",
            "derived_from": list(a.derived_from),
        }
    return out


def _label(model: MergedOntology, local: str) -> str:
    cls = model.classes.get(local)
    if cls is not None:
        return cls.label
    ind = model.individuals.get(local)
    if ind is not None:
        return ind.label
    merge = next((m for m in model.merges if m.concept_local == local), None)
    return merge.concept_name if merge is not None else local


def _source(model: MergedOntology, local: str) -> str:
    cls = model.classes.get(local)
    if cls is not None:
        return cls.structured_source if cls.source == "structured" else cls.documents_source
    ind = model.individuals.get(local)
    if ind is not None:
        return ind.documents_source
    merge = next((m for m in model.merges if m.concept_local == local), None)
    if merge is not None:
        term = model.classes.get(merge.term_local)
        return merge.documents_source or (term.documents_source if term else "")
    return ""


def describe(
    model: MergedOntology, kind: str, key: str, rels: dict[str, dict[str, Any]] | None = None
) -> dict[str, str] | None:
    """``{label, area, fingerprint}`` of a subject of *model*; None when it is not there."""
    if kind in ("concept", "term"):
        if kind_of(model, key) != kind:
            return None
        return {
            "label": _label(model, key),
            "area": _source(model, key),
            "fingerprint": fingerprint(model, kind, key),
        }
    if kind == "relation":
        rel = (relations(model) if rels is None else rels).get(key)
        if rel is None:
            return None
        return {
            "label": f"{_label(model, rel['subject'])} {rel['label']} "
            f"{_label(model, rel['object'])}",
            "area": rel["owner"] or _source(model, rel["subject"]),
            "fingerprint": fingerprint(model, kind, key, rels),
        }
    return None


def _quotes(model: MergedOntology, evidence: Iterable[str]) -> list[str]:
    seen = []
    for ev in dict.fromkeys(evidence):
        row = model.evidence.get(ev)
        if row is not None:
            seen.append(" ".join(row.quote.split()))
    return sorted(set(seen))


def fingerprint(
    model: MergedOntology, kind: str, key: str, rels: dict[str, dict[str, Any]] | None = None
) -> str:
    """A hash of what a confirmation of the subject rests on: a document concept's quotes,
    a Term's tables and columns, a relation's two ends and quotes. Empty when the subject
    is not in *model*."""
    if kind == "term":
        cls = model.classes.get(key)
        if cls is None:
            return ""
        columns = sorted(
            (p.label, p.range)
            for p in model.properties.values()
            if p.kind == "datatype" and (p.domain == key or p.subject_node == key)
        )
        body: Any = {"tables": sorted(cls.tables), "columns": columns}
    elif kind == "concept":
        if kind_of(model, key) != "concept":
            return ""
        body = {"quotes": _quotes(model, trust.grounds(model, key)), "name": _label(model, key)}
    elif kind == "relation":
        rel = (relations(model) if rels is None else rels).get(key)
        if rel is None:
            return ""
        body = {
            "subject": rel["subject"],
            "object": rel["object"],
            "predicate": rel["predicate"],
            "quotes": _quotes(model, rel["derived_from"]),
        }
    else:
        return ""
    canon = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:32]


# --- the state of one revision ---------------------------------------------------------------


class VerifiedState:
    """What is marked in one revision of one project. Built once per request."""

    def __init__(
        self,
        model: MergedOntology,
        *,
        decisions: Iterable[Any] = (),
        revision: int | None = None,
        rows: Iterable[Confirmation] | None = None,
        latest: dict[tuple[str, str], Confirmation] | None = None,
        experts: frozenset[tuple[str, str]] = frozenset(),
        names: dict[str, str] | None = None,
        ids: dict[str, str] | None = None,
    ) -> None:
        self.model = model
        #: ``{(kind, key): Track}``; *latest* (one row per subject) is the short form
        self.tracks: dict[tuple[str, str], Track] = tracks(
            rows if rows is not None else sorted((latest or {}).values(), key=lambda r: r.id or 0)
        )
        self.experts = experts
        self.names = names or {}
        self.ids = ids or {}
        self.revision = revision
        #: accounts off: nobody is named
        self.anonymous = False
        self._rels: dict[str, dict[str, Any]] | None = None
        self._cache: dict[tuple[str, str], dict[str, Any] | None] = {}
        self._owners: dict[str, list[str]] | None = None
        self._rel_owners: dict[str, list[str]] | None = None
        #: concept local -> the applied decision that confirms it (the newest one)
        self.decided: dict[str, Any] = {}
        if revision is not None:
            for d in decisions:
                if (
                    (d.kind, d.decision) in trust._CONFIRMING
                    and d.applied_revision is not None
                    and d.applied_revision <= revision
                ):
                    local = f"concept-{slug(d.subject_key)}"
                    held = self.decided.get(local)
                    if held is None or (d.decided_at or "") >= (held.decided_at or ""):
                        self.decided[local] = d

    @property
    def rels(self) -> dict[str, dict[str, Any]]:
        if self._rels is None:
            self._rels = relations(self.model)
        return self._rels

    def _mark(
        self,
        kind: str,
        key: str,
        by: str,
        at: str,
        *,
        origin: str,
        row: Confirmation | None,
        info: dict[str, str],
    ) -> dict[str, Any]:
        named = (by or "").lower() not in NOBODY and not self.anonymous
        stale = bool(
            row is not None
            and row.fingerprint
            and info["fingerprint"]
            and row.fingerprint != info["fingerprint"]
        )
        return {
            "by": person_key(by, self.ids) if named else None,
            "by_name": display_name(by, self.names) if named else None,
            "at": at,
            "expert": named and (info["area"], by.lower()) in self.experts,
            "stale": stale,
            "origin": origin,
            "area": info["area"],
            "agent_assisted": bool(row.agent_assisted) if row is not None else False,
        }

    def _elsewhere(self, row: Confirmation | None) -> bool:
        """*row* was made against a newer revision than the one read here: it says nothing
        about this one (and a reader of an older revision is not told of a newer one)."""
        if row is None or row.revision is None or self.revision is None:
            return False
        return row.revision > self.revision

    def of(self, kind: str, key: str) -> dict[str, Any] | None:
        """The mark of a subject, or None."""
        cached = self._cache.get((kind, key), ...)
        if cached is not ...:
            return cached  # type: ignore[return-value]
        track = self.tracks.get((kind, key)) or Track()
        info = describe(self.model, kind, key, self.rels) if self.model is not None else None
        if info is None:  # not in this revision (a later build dropped or renamed it)
            self._cache[(kind, key)] = None
            return None
        found: list[dict[str, Any]] = []
        row = track.explicit_confirm
        if row is not None and not self._elsewhere(row):
            found.append(
                self._mark(kind, key, row.actor, row.at, origin="explicit", row=row, info=info)
            )
        d = self.decided.get(key) if kind == "concept" else None
        if d is not None and self._decided(key):
            basis = track.decision
            if basis is not None and self._elsewhere(basis):
                basis = None
            found.append(
                self._mark(
                    kind, key, d.decided_by, d.decided_at, origin="decision", row=basis, info=info
                )
            )
        mark = None
        if found:
            # the one that holds first, then the newer
            found.sort(key=lambda m: m["at"] or "", reverse=True)
            found.sort(key=lambda m: m["stale"])
            mark = found[0]
        self._cache[(kind, key)] = mark
        return mark

    def of_local(self, local: str) -> dict[str, Any] | None:
        """The mark of a class, individual or folded concept by its model local."""
        kind = kind_of(self.model, local)
        return self.of(kind, local) if kind else None

    def quote_owners(self, evidence: str) -> list[str]:
        """The document concepts (classes, individuals, concepts folded into a Term) whose
        own evidence includes the row *evidence*."""
        if self._owners is None:
            owners: dict[str, list[str]] = {}
            for cls in self.model.classes.values():
                if cls.source != "structured":
                    for ev in cls.derived_from:
                        owners.setdefault(ev, []).append(cls.local)
            for ind in self.model.individuals.values():
                for ev in ind.derived_from:
                    owners.setdefault(ev, []).append(ind.local)
            for merge in self.model.merges:
                for ev in merge.derived_from:
                    owners.setdefault(ev, []).append(merge.concept_local)
            self._owners = owners
        return self._owners.get(evidence, [])

    def quote_relations(self, evidence: str) -> list[str]:
        """The relations (by id) whose own evidence includes the row *evidence*."""
        if self._rel_owners is None:
            owners: dict[str, list[str]] = {}
            for key, rel in self.rels.items():
                for ev in rel.get("derived_from") or ():
                    owners.setdefault(ev, []).append(key)
            self._rel_owners = owners
        return self._rel_owners.get(evidence, [])

    def of_quote(self, evidence: str, under: Iterable[str] = ()) -> dict[str, Any] | None:
        """The mark an evidence quote carries: the one of a document concept, or of a
        relation, that lists it as its own evidence -- that subject's fingerprint covers
        the quote, so a changed quote makes the mark stale. *under* narrows it to those
        subjects (the ones a quote is shown for). A Term's confirmation covers its tables
        and columns only: the quotes folded into a Term are marked by the folded concept,
        never by the Term."""
        want = set(under)
        marks = []
        for kind, owners in (
            ("concept", self.quote_owners(evidence)),
            ("relation", self.quote_relations(evidence)),
        ):
            for key in owners:
                if want and key not in want:
                    continue
                mark = self.of(kind, key)
                if mark is not None:
                    marks.append(mark)
        if not marks:
            return None
        marks.sort(key=lambda m: m["stale"])
        return marks[0]

    def of_quotes(self, local: str) -> dict[str, Any] | None:
        """The mark the evidence quotes listed under *local* carry when nothing says which
        quote: a document concept's own mark, nothing for a Term (see :meth:`of_quote`)."""
        return self.of("concept", local) if kind_of(self.model, local) == "concept" else None

    def withdrawn(self) -> frozenset[str]:
        """The concepts a review decision confirms but whose confirmation a reviewer took
        back since (answer feedback): no longer ``confirmed`` in the trust status."""
        return frozenset(k for k in self.decided if not self._decided(k))

    def _decided(self, key: str) -> bool:
        """The decision on concept *key* still confirms it (not withdrawn since)."""
        d = self.decided.get(key)
        if d is None:
            return False
        track = self.tracks.get(("concept", key)) or Track()
        gone = track.withdrawn
        if gone is None:
            return True
        # by row order when the decision has a row, else by time
        if track.decision is not None:
            return (gone.id or 0) < (track.decision.id or 0)
        return (gone.at or "") < (d.decided_at or "")

    def weight(self, local: str) -> bool:
        """True when *local* is marked and the mark still holds (not stale): what the
        retrieval boost and the claim check treat as person-confirmed."""
        mark = self.of_local(local)
        return bool(mark) and not mark["stale"]  # type: ignore[index]

    def counts(self, locals_: Iterable[str]) -> dict[str, int]:
        """``{verified, stale, relations}``: marked concepts among *locals_* (stale ones
        counted apart) and marked relations."""
        verified = stale = 0
        for local in locals_:
            mark = self.of_local(local)
            if mark is None:
                continue
            if mark["stale"]:
                stale += 1
            else:
                verified += 1
        rel_marks = [self.of("relation", key) for key in self.rels]
        return {
            "verified": verified,
            "stale": stale + sum(1 for m in rel_marks if m and m["stale"]),
            "relations": sum(1 for m in rel_marks if m and not m["stale"]),
        }


def users(store: Any) -> tuple[dict[str, str], dict[str, str]]:
    """``({email: name}, {email: account id})`` of the accounts (accounts mode)."""
    try:
        from ontology.store.db import root_store

        with root_store(store)._conn() as conn:
            rows = conn.execute("SELECT id, email, name FROM users").fetchall()
    except Exception:  # noqa: BLE001 - a store without the accounts tables: nobody
        return {}, {}
    names = {str(r["email"]).lower(): str(r["name"]) for r in rows if r["name"]}
    ids = {str(r["email"]).lower(): str(r["id"]) for r in rows}
    return names, ids


def user_names(store: Any) -> dict[str, str]:
    """``{email: name}`` of the users who have a name (accounts mode)."""
    return users(store)[0]


def load_state(view: Any, model: MergedOntology, revision: int | None) -> VerifiedState:
    """:class:`VerifiedState` of *revision* of the project *view*."""
    decisions = view.decisions()
    rows = [d for kind in ("alignment", "concept", "definition") for d in decisions.list(kind)]
    conf = view.confirmations()
    names, ids = users(view)
    return VerifiedState(
        model,
        decisions=rows,
        revision=revision,
        rows=conf.all(),
        experts=conf.expert_pairs(),
        names=names,
        ids=ids,
    )


# --- recording -----------------------------------------------------------------------------


def backfill(view: Any) -> int:
    """Copy the confirming decisions made before v27 into the history, once per project
    (``origin = backfill``, no fingerprint: their content at the time is unknown), in one
    write transaction (:meth:`~ontology.store.confirmations.Confirmations.backfill_rows`).
    Returns how many rows were written."""
    conf = view.confirmations()
    if conf.backfilled():
        return 0
    rows: list[Confirmation] = []
    seen: set[str] = set()
    decisions = view.decisions()
    for kind in ("alignment", "concept", "definition"):
        for d in decisions.list(kind):
            if (d.kind, d.decision) not in trust._CONFIRMING:
                continue
            local = f"concept-{slug(d.subject_key)}"
            if local in seen:
                continue
            seen.add(local)
            rows.append(
                Confirmation(
                    "concept",
                    local,
                    origin="backfill",
                    actor=d.decided_by or ANONYMOUS,
                    at=d.decided_at,
                    revision=d.applied_revision,
                    label=str(d.payload.get("concept_name") or ""),
                    agent_assisted=bool(d.payload.get("agent_proposal")),
                )
            )
    return conf.backfill_rows(rows)


def record_decision(
    view: Any,
    model: MergedOntology | None,
    revision: int | None,
    *,
    kind: str,
    subject_key: str,
    confirms: bool,
    actor: str,
    user_id: str | None = None,
    agent_assisted: bool = False,
    label: str = "",
) -> Confirmation | None:
    """Append what a review decision means for the decision track of the history: a
    ``confirm`` row when it confirms the concept, a ``revoke`` row when it leaves a concept
    confirmed by a decision unconfirmed (a rejection replacing an acceptance, an undo).
    Nothing when no decision confirmed the concept before and none does now. The explicit
    track (somebody's Confirm) is never touched."""
    if kind not in ("alignment", "concept", "definition") or not subject_key:
        return None
    local = f"concept-{slug(subject_key)}"
    conf = view.confirmations()
    info = describe(model, "concept", local) if model is not None else None
    if confirms:
        return conf.record(
            Confirmation(
                "concept",
                local,
                origin="decision",
                actor=actor or ANONYMOUS,
                user_id=user_id,
                revision=revision,
                fingerprint=info["fingerprint"] if info else "",
                area=info["area"] if info else "",
                label=(info["label"] if info else "") or label,
                agent_assisted=agent_assisted,
            )
        )
    last = tracks(conf.history("concept", local)).get(("concept", local), Track()).decision
    if last is None:
        return None
    decisions = view.decisions()
    still = any(
        (d.kind, d.decision) in trust._CONFIRMING
        for k in ("alignment", "concept", "definition")
        if (d := decisions.get(k, subject_key)) is not None
    )
    if still:
        return None
    return conf.record(
        Confirmation(
            "concept",
            local,
            action="revoke",
            origin="decision",
            actor=actor or ANONYMOUS,
            user_id=user_id,
            revision=revision,
            area=last.area,
            label=last.label,
        )
    )


def withdraw(
    view: Any,
    kind: str,
    key: str,
    *,
    actor: str,
    user_id: str | None = None,
    revision: int | None = None,
    note: str = "",
) -> Confirmation:
    """Take back whatever confirmation of the subject stands, of either track (a reviewer
    found the evidence wrong): a ``feedback`` revoke row."""
    conf = view.confirmations()
    last = conf.latest_of(kind, key)
    return conf.record(
        Confirmation(
            kind,
            key,
            action="revoke",
            origin="feedback",
            actor=actor or ANONYMOUS,
            user_id=user_id,
            revision=revision,
            area=last.area if last else "",
            label=last.label if last else "",
            note=note,
        )
    )


# --- contributors ----------------------------------------------------------------------------


def contributors(
    rows: list[Confirmation],
    *,
    experts: frozenset[tuple[str, str]],
    threshold: int,
    area_of: Callable[[str, str], str],
    names: dict[str, str] | None = None,
    ids: dict[str, str] | None = None,
    now: datetime | None = None,
    with_overturned: bool = False,
    with_names: bool = True,
    with_emails: bool = False,
) -> dict[str, Any]:
    """Who confirmed how much, from the history *rows* (oldest first).

    A person's count in an area is the subjects on which a confirmation of theirs stands,
    on either track (:func:`ontology.store.confirmations.tracks`): an explicit confirm not
    taken back, or the confirm of a review decision still in force. ``overturned`` (only
    *with_overturned*): their confirmations somebody else took back afterwards. People are
    keyed by :func:`person_key`; the sign-in name (``email``) only *with_emails* (who may
    read the member list). Without *with_names* (accounts off) only the totals and the
    areas are returned. Actors in :data:`NOBODY` are counted in the totals, never listed."""
    names = names or {}
    now = now or datetime.now(timezone.utc)
    week_ago = (now - timedelta(days=7)).isoformat()
    #: (kind, key) -> {"explicit": row | None, "decision": row | None}
    standing: dict[tuple[str, str], dict[str, Confirmation | None]] = {}
    overturned: dict[str, int] = {}
    week = 0

    def end(slot: dict[str, Confirmation | None], track: str, by: Confirmation) -> None:
        prev = slot.get(track)
        # taking back one's own confirmation is not being overturned
        if prev is not None and prev.actor.lower() != by.actor.lower():
            overturned[prev.actor.lower()] = overturned.get(prev.actor.lower(), 0) + 1
        slot[track] = None

    for row in rows:
        slot = standing.setdefault(
            (row.subject_kind, row.subject_key), {"explicit": None, "decision": None}
        )
        track = "explicit" if row.origin == "explicit" else "decision"
        if row.origin == "feedback":
            if row.action == "revoke":
                end(slot, "explicit", row)
                end(slot, "decision", row)
            continue
        if row.action == "confirm":
            if (row.at or "") >= week_ago:
                week += 1
            slot[track] = row
        else:
            end(slot, track, row)
    people: dict[str, dict[str, Any]] = {}
    areas: dict[str, dict[str, Any]] = {}
    total = 0

    def person_of(actor: str) -> dict[str, Any]:
        return people.setdefault(actor, {"total": 0, "areas": {}, "last_at": "", "kinds": {}})

    for (kind, key), slot in standing.items():
        held = [r for r in slot.values() if r is not None]
        if not held:
            continue
        total += 1
        area = next((r.area for r in held if r.area), "") or area_of(kind, key) or ""
        bucket = areas.setdefault(area, {"area": area, "confirmed": 0, "people": {}})
        bucket["confirmed"] += 1
        for actor in {r.actor.lower() for r in held}:  # once per person and subject
            bucket["people"][actor] = bucket["people"].get(actor, 0) + 1
            person = person_of(actor)
            person["total"] += 1
            person["areas"][area] = person["areas"].get(area, 0) + 1
            person["kinds"][kind] = person["kinds"].get(kind, 0) + 1
            person["last_at"] = max(
                [person["last_at"], *[r.at or "" for r in held if r.actor.lower() == actor]]
            )
    for area, actor in experts:  # a designated expert shows even with nothing standing
        areas.setdefault(area, {"area": area, "confirmed": 0, "people": {}})
        person_of(actor.lower())

    def listed(actor: str) -> bool:
        return with_names and actor not in NOBODY

    out_people = []
    for actor, person in people.items():
        if not listed(actor):
            continue
        own = sorted(set(person["areas"]) | {a for a, who in experts if who == actor})
        entry: dict[str, Any] = {
            "actor": person_key(actor, ids),
            "name": display_name(actor, names),
            "total": person["total"],
            "last_at": person["last_at"] or None,
            "kinds": person["kinds"],
            "areas": [
                {
                    "area": a,
                    "count": person["areas"].get(a, 0),
                    "eligible": person["areas"].get(a, 0) >= threshold,
                    "expert": (a, actor) in experts,
                }
                for a in own
            ],
            "expert": any((a, actor) in experts for a in own),
        }
        if with_emails:
            entry["email"] = actor
        if with_overturned:
            entry["overturned"] = overturned.get(actor, 0)
        out_people.append(entry)
    out_people.sort(key=lambda p: (-p["total"], p["name"] or "", p["actor"]))
    out_areas = []
    for area in sorted(areas):
        bucket = areas[area]
        named = [a for a in bucket["people"] if listed(a)]
        out_areas.append(
            {
                "area": area,
                "confirmed": bucket["confirmed"],
                "experts": sorted(person_key(who, ids) for a, who in experts if a == area)
                if with_names
                else [],
                "people": [
                    {
                        "actor": person_key(a, ids),
                        "name": display_name(a, names),
                        "count": bucket["people"][a],
                    }
                    for a in sorted(named, key=lambda a: (-bucket["people"][a], a))
                ],
            }
        )
    return {
        "threshold": threshold,
        "total": total,
        "week": week,
        "people": out_people,
        "areas": out_areas,
    }

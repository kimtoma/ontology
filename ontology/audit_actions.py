# SPDX-License-Identifier: MIT
"""The registry of audit-log action names: the single source of truth for every action the
service writes (``ctx.audit(...)``, ``audit(...)``, ``Accounts.record(...)``, the CLI).

The audit page's action filter is served from this registry merged with the distinct
actions already in the log (``GET /api/audit/actions``), and the UI labels every action
with the i18n keys ``audit.action.<name>`` (en and ko). ``tests/test_audit_actions.py``
scans every call site and fails when a literal action is missing here or a label is
missing in the UI, so the filter cannot drift from what is logged.
"""

from __future__ import annotations

#: action name -> where it is written (documentation only).
AUDIT_ACTIONS: dict[str, str] = {
    # sign-in (web/auth.py)
    "login_ok": "auth",
    "login_failed": "auth",
    "logout": "auth",
    "magic_link_sent": "auth",
    "password_set": "auth",
    "password_change": "auth",
    "password_change_failed": "auth",
    # users and members
    "user.create": "cli",
    "user.invite": "accounts",
    "user.update": "accounts",
    "user.enable": "cli",
    "user.disable": "cli",
    "user.link": "accounts",
    "user.clearance": "accounts",
    "user.sso_unlink": "cli",
    "user.sso_allow_link": "cli",
    "member.add": "accounts",
    "member.role": "accounts",
    "member.remove": "accounts",
    # agent access
    "token.create": "agent",
    "token.rotate": "agent",
    "token.revoke": "agent",
    "proposal.create": "agent",
    # builds, sources, samples
    "run.start": "runs",
    "run.cancel": "runs",
    "source.add": "sources",
    "source.delete": "sources",
    "source.grade": "sources",
    "samples.load": "samples",
    "samples.try": "samples",
    # review and verification
    "review.draft": "review",
    "review.decide": "review",
    "review.undo": "review",
    "claim.verify": "verify",
    # human confirmations, experts and answer feedback (web/verified_api.py)
    "confirmation.confirm": "verified",
    "confirmation.revoke": "verified",
    "expert.designate": "verified",
    "expert.remove": "verified",
    "expert.threshold": "verified",
    "playground.feedback": "verified",
    # publish approval (ontology/publishing.py)
    "revision.publish": "publishing",
    "revision.restore": "publishing",
    "project.publish_approval": "publishing",
    # evaluation
    "eval.item.add": "eval",
    "eval.item.import": "eval",
    "eval.item.delete": "eval",
    "eval.run.start": "eval",
    "eval.run.cancel": "eval",
    # playground
    "playground.conversation.share": "playground",
    "playground.check.add": "playground",
    "playground.check.delete": "playground",
    "playground.check.run": "playground",
    # grade-based model routing: a request refused because of its data grade
    "model.refused": "routing",
    # per-user clearance: a request refused because the user's clearance is below the grade
    "clearance.refused": "projects",
    # settings and projects
    "settings.update": "settings",
    "settings.restart": "settings",
    "project.create": "projects",
    "project.rename": "projects",
    "project.archive": "projects",
    "project.unarchive": "projects",
    "project.delete": "projects",
}


def known_actions() -> list[str]:
    return sorted(AUDIT_ACTIONS)

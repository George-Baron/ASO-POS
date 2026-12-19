"""Publish hooks: business events become webhook events once the outbox dispatcher runs them (never inside the business transaction)."""
from __future__ import annotations

from apps.core import events
from apps.integration.services import webhooks

NAMES = {events.APPROVAL_APPROVED: "approval.approved", events.APPROVAL_REJECTED: "approval.rejected", events.APPROVAL_CANCELLED: "approval.cancelled"}


def _make(event_type: str):
    def handler(payload: dict) -> None:
        cid = payload.get("company_id")
        rid = payload.get("request_id")
        if cid and rid:
            webhooks.publish(company_id=cid, event_type=event_type, event_id=f"{event_type}:{rid}", payload={k: v for k, v in payload.items() if k != "company_id"})
    return handler


def register() -> None:
    for name, et in NAMES.items():
        events.subscribe(name, _make(et), atomic=False)

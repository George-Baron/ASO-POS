"""Per-request context (request id, IP, terminal) readable from services, jobs and sync handlers."""

from __future__ import annotations

import contextvars
from dataclasses import dataclass


@dataclass(frozen=True)
class RequestContext:
    request_id: str = ""
    ip: str | None = None
    terminal_id: str = ""
    user_agent: str = ""


_ctx: contextvars.ContextVar[RequestContext] = contextvars.ContextVar("aso_request_ctx", default=RequestContext())  # noqa: B039 - frozen dataclass, safe as default


def set_context(ctx: RequestContext) -> contextvars.Token:
    return _ctx.set(ctx)


def reset_context(token: contextvars.Token) -> None:
    _ctx.reset(token)


def get_context() -> RequestContext:
    return _ctx.get()

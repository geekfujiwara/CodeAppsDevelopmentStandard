"""Extension point for mailbox automation on the authenticated Invocations route."""

from __future__ import annotations

from typing import Any

CONTRACT = "trade-mail-v1"
EVENT_TYPE = "trade_mail_event"
DELIVERY_TYPE = "trade_mail_delivery"
CAPABILITY_TYPE = "trade_mail_capabilities"
MAIL_TYPES = (EVENT_TYPE, DELIVERY_TYPE)
CAPABILITY_SESSION_PREFIX = "mail-capability-probe-"


class MailInvocationNotImplemented(RuntimeError):
    """The project has not attached a domain-specific mail handler."""


def is_capability_probe_session(session_id: str | None) -> bool:
    return str(session_id or "").startswith(CAPABILITY_SESSION_PREFIX)


def capabilities(handler: Any) -> dict[str, Any]:
    implemented = bool(
        callable(getattr(handler, "handle_trade_mail_event", None))
        and callable(getattr(handler, "handle_trade_mail_delivery", None))
    )
    return {
        "contract": CONTRACT,
        "implemented": implemented,
        "types": list(MAIL_TYPES) if implemented else [],
    }


async def dispatch(handler: Any, kind: str, body: dict[str, Any]) -> dict[str, Any]:
    if kind == EVENT_TYPE:
        method = getattr(handler, "handle_trade_mail_event", None)
        payload = body.get("mail") or {}
    elif kind == DELIVERY_TYPE:
        method = getattr(handler, "handle_trade_mail_delivery", None)
        payload = body.get("delivery") or {}
    else:
        raise ValueError(f"Unsupported mail invocation type: {kind}")
    if not callable(method):
        raise MailInvocationNotImplemented(
            "mail_invocation_handler does not implement the approved contract"
        )
    result = await method(payload)
    if not isinstance(result, dict):
        raise TypeError("Mail invocation handler must return a JSON object")
    return result

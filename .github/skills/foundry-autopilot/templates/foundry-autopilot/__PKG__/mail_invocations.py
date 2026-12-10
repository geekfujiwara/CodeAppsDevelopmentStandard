"""Extension point for mailbox automation on the authenticated Invocations route."""

from __future__ import annotations

from typing import Any

CONTRACT = "trade-mail-v1"
EVENT_TYPE = "trade_mail_event"
DELIVERY_TYPE = "trade_mail_delivery"
POLL_TYPE = "trade_mail_poll"
GRAPH_PAGE_TYPE = "trade_mail_graph_page"
CAPABILITY_TYPE = "trade_mail_capabilities"
MAIL_TYPES = (EVENT_TYPE, DELIVERY_TYPE, POLL_TYPE, GRAPH_PAGE_TYPE)
CAPABILITY_SESSION_PREFIX = "mail-capability-probe-"


class MailInvocationNotImplemented(RuntimeError):
    """The project has not attached a domain-specific mail handler."""


def is_capability_probe_session(session_id: str | None) -> bool:
    return str(session_id or "").startswith(CAPABILITY_SESSION_PREFIX)


def capabilities(handler: Any) -> dict[str, Any]:
    event_transport = bool(
        callable(getattr(handler, "handle_trade_mail_event", None))
        and callable(getattr(handler, "handle_trade_mail_delivery", None))
    )
    poll_transport = bool(
        callable(getattr(handler, "handle_trade_mail_poll", None))
        and callable(getattr(handler, "handle_trade_mail_graph_page", None))
        and callable(getattr(handler, "handle_trade_mail_delivery", None))
    )
    implemented_types = []
    if event_transport:
        implemented_types.extend((EVENT_TYPE, DELIVERY_TYPE))
    if poll_transport:
        implemented_types.extend(
            (POLL_TYPE, GRAPH_PAGE_TYPE, DELIVERY_TYPE)
        )
    return {
        "contract": CONTRACT,
        "implemented": bool(implemented_types),
        "types": list(dict.fromkeys(implemented_types)),
    }


async def dispatch(handler: Any, kind: str, body: dict[str, Any]) -> dict[str, Any]:
    if kind == EVENT_TYPE:
        method = getattr(handler, "handle_trade_mail_event", None)
        payload = body.get("mail") or {}
    elif kind == DELIVERY_TYPE:
        method = getattr(handler, "handle_trade_mail_delivery", None)
        payload = body.get("delivery") or {}
    elif kind == POLL_TYPE:
        method = getattr(handler, "handle_trade_mail_poll", None)
        payload = body
    elif kind == GRAPH_PAGE_TYPE:
        method = getattr(handler, "handle_trade_mail_graph_page", None)
        poll = body.get("poll")
        page = body.get("page")
        if not isinstance(poll, dict) or not isinstance(page, dict):
            raise ValueError(
                "trade_mail_graph_page requires poll and page objects"
            )
        payload = {"poll": poll, "page": page}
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

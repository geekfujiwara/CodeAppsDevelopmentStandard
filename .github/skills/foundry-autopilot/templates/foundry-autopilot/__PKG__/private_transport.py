"""Keep sensitive document and conversation transport out of application telemetry."""

import logging
from contextlib import asynccontextmanager
from contextvars import ContextVar

from opentelemetry.instrumentation.utils import suppress_instrumentation

_PRIVATE_TRANSPORT: ContextVar[bool] = ContextVar("private_transport", default=False)


class _TransportLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _PRIVATE_TRANSPORT.get()


for _name in ("httpx", "httpx2", "mcp.client.streamable_http", "mcp.shared.session",
              "mcp.shared.session._session", "microsoft_agents.hosting.core.connector.client.connector_client"):
    logging.getLogger(_name).addFilter(_TransportLogFilter())


@asynccontextmanager
async def private_transport():
    state = _PRIVATE_TRANSPORT.set(True)
    try:
        with suppress_instrumentation():
            yield
    finally:
        _PRIVATE_TRANSPORT.reset(state)

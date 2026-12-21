"""Timely Teams progress without a stream of intermediate tool messages."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime, timezone

import aiohttp
import httpx

logger = logging.getLogger(__name__)
PROGRESS_INTERVAL_SECONDS = 60
PROGRESS_CHANGE_INTERVAL_SECONDS = 15


class TurnProgress:
    def __init__(
        self, send: Callable[[str], Awaitable[object]] | None, *, received_at: datetime | None = None,
    ) -> None:
        self._send = send
        self._received_at = received_at
        self._started_at: float = 0
        self._stage = "依頼の内容と、使える情報を確認しています。"
        self._last_report: float | None = None
        self._last_reported_stage = ""
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self):
        if self._send is not None:
            elapsed = 0.0
            if isinstance(self._received_at, datetime) and self._received_at.utcoffset() is not None:
                elapsed = max(0.0, (datetime.now(timezone.utc) - self._received_at).total_seconds())
            self._started_at = asyncio.get_running_loop().time() - elapsed
            self._task = asyncio.create_task(self._report_periodically())
        return self

    async def __aexit__(self, *_exc) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task

    def stage(self, text: str) -> None:
        self._stage = text

    async def event(self, text: str) -> None:
        self.stage(text)
        if (self._last_report is None or (
            text != self._last_reported_stage
            and asyncio.get_running_loop().time() - self._last_report >= PROGRESS_CHANGE_INTERVAL_SECONDS
        )):
            await self._report()

    async def _report(self) -> None:
        if self._send is None:
            return
        self._last_report = asyncio.get_running_loop().time()
        stage = self._stage
        try:
            async with asyncio.timeout(8):
                await self._send(stage)
            self._last_reported_stage = stage
        except (TimeoutError, aiohttp.ClientError, httpx.HTTPError, ValueError) as error:
            logger.warning("Teams progress could not be sent: %s", type(error).__name__)

    async def _report_periodically(self) -> None:
        loop = asyncio.get_running_loop()
        started = self._started_at
        while True:
            last = self._last_report if self._last_report is not None else started
            remaining = last + PROGRESS_INTERVAL_SECONDS - loop.time()
            if remaining > 0:
                await asyncio.sleep(remaining)
            elif self._stage != self._last_reported_stage:
                await self._report()
            else:
                await asyncio.sleep(PROGRESS_INTERVAL_SECONDS)

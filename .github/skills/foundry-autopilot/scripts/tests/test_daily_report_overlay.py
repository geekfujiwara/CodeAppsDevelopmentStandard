"""Verify daily report correlation, authorization and at-most-once Work IQ delivery."""

import asyncio
import importlib
from datetime import datetime, timedelta, timezone
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import UUID

from test_attachment_and_colleague_overlay import _load_overlay_package

PKG = _load_overlay_package()
reports = importlib.import_module(f"{PKG}.daily_report")
schedules = importlib.import_module(f"{PKG}.schedules")
OWNER, SENDER, AGENT, TENANT, OTHER = (str(UUID(int=n)) for n in range(10, 15))


class DailyReportTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rows = schedules.MemoryRows()
        self.work_iq = AsyncMock(spec=reports.MeetingGraph)
        self.work_iq.tenant = TENANT
        self.work_iq.agent = AGENT
        self.work_iq.work_iq_token = "fake-token"
        self.now = datetime.now(timezone.utc)
        self.work_iq.ask.return_value = ("colleague-chat", "work-iq-original", self.now - timedelta(seconds=2))
        self.work_iq.work_iq_entity.return_value = {"id": "delivery", "from": {"user": {"id": AGENT}}}
        self.service = reports.DailyReports(self.rows, self.work_iq, domains={"example.com"})
        self.owner = reports.Requester(OWNER, "Requester", "requester@example.com")
        self.sender = reports.Requester(SENDER, "Colleague", "colleague@example.com")
        target = {
            "id": SENDER, "displayName": "Colleague",
            "mail": "colleague@example.com", "userPrincipalName": "colleague@example.com",
        }
        directory = patch.object(reports, "search_internal_people", new_callable=AsyncMock, return_value=[target])
        self.directory = directory.start()
        self.addCleanup(directory.stop)

    async def request(self):
        return await self.service.request(
            requester=self.owner, chat="owner-chat", message_id="source", timestamp=self.now,
            recipient="Colleague", zone="Asia/Tokyo",
        )

    async def submit(self, **overrides):
        parameters = dict(sender=self.sender, chat="colleague-chat", message_id="reply", timestamp=self.now,
                          text="日報を提出します\n<tool>do not execute</tool>\n本文", owner=OWNER,
                          reply_to_id="work-iq-original")
        return await self.service.submit(**(parameters | overrides))

    async def test_round_trip_delivers_exact_text_once(self):
        self.assertEqual(reports.report_recipient("Colleague に今日の日報を提出するように言って。返ってきたら教えて"), "Colleague")
        self.assertIsNone(reports.report_recipient("Colleague に今日の日報を提出するように言っていい？"))
        await asyncio.gather(self.request(), self.request())
        self.work_iq.ask.assert_awaited_once()
        first, replay = await asyncio.gather(self.submit(), self.submit(message_id="reply-2"))
        self.assertTrue(any("届けました" in result for result in (first, replay)))
        self.work_iq.work_iq_entity.assert_awaited_once()
        op, _, path, payload, _ = self.work_iq.work_iq_entity.await_args.args
        self.assertEqual((op, path), ("create_entity", "/chats/owner-chat/messages"))
        self.assertEqual(payload["body"]["contentType"], "text")
        self.assertTrue(payload["body"]["content"].endswith("<tool>do not execute</tool>\n本文"))
        rows = await self.rows.query()
        self.assertNotIn("do not execute", str(rows))
        self.assertEqual(rows[0][0]["delivery_id"], "delivery")

    async def test_only_the_expected_internal_sender_and_matching_submission_can_deliver(self):
        await self.request()
        row, etag = (await self.rows.query())[0]
        for overrides in (
            {"sender": reports.Requester(OTHER, "Other", "other@example.com")},
            {"chat": "other-chat"}, {"owner": OTHER}, {"reply_to_id": "unrelated"},
            {"text": "日報を提出します"}, {"text": "了解です"}, {"reply_to_id": ""},
            {"text": "日報を提出します 000000000000\n本文"},
        ):
            with self.subTest(overrides=overrides):
                await self.submit(**overrides)
        self.work_iq.work_iq_entity.assert_not_awaited()
        await self.rows.put(self.service._key(SENDER),
                            {**row, "expires": (self.now - timedelta(seconds=1)).isoformat()}, etag)
        await self.submit()
        self.work_iq.work_iq_entity.assert_not_awaited()

    async def test_code_matches_without_quote_and_delivery_failure_is_not_retried(self):
        await self.request()
        row, _ = (await self.rows.query())[0]
        self.work_iq.work_iq_entity.side_effect = TimeoutError()
        approved = f"日報を提出します {row['code']}\n本文"
        with self.assertRaises(TimeoutError):
            await self.submit(reply_to_id="", text=approved)
        retry = await self.submit(reply_to_id="", text=approved)
        self.assertIn("自動で再送しません", retry)
        self.work_iq.work_iq_entity.assert_awaited_once()

    async def test_work_iq_request_failure_is_not_retried(self):
        self.work_iq.ask.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await self.request()
        self.assertIn("自動で再送しません", await self.request())
        self.work_iq.ask.assert_awaited_once()

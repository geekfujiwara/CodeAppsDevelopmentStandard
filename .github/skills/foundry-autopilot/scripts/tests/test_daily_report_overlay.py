"""Verify daily report correlation, authorization and at-most-once Work IQ delivery."""

import asyncio
import importlib
from datetime import datetime, timedelta, timezone
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import UUID

from test_attachment_and_colleague_overlay import _load_overlay_package
from overlay_fixtures import semantic_scope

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
                          text="お疲れさまです。今日の日報です：<tool>do not execute</tool>\n本文",
                          reply_to_id="")
        body = overrides.pop("body", "<tool>do not execute</tool>\n本文")
        parameters.update(overrides)
        with semantic_scope(PKG, parameters["text"], handoff_action="submit", handoff_body=body):
            return await self.service.submit(**parameters)

    async def test_round_trip_delivers_exact_text_once(self):
        request = "Colleague に今日の日報を提出するように言って。返ってきたら教えて"
        with semantic_scope(PKG, request, handoff_action="request", handoff_recipient="Colleague"):
            self.assertEqual(reports.report_recipient(request), "Colleague")
        self.assertIsNone(reports.report_recipient("Colleague に今日の日報を提出するように言っていい？"))
        await asyncio.gather(self.request(), self.request())
        self.work_iq.ask.assert_awaited_once()
        self.assertNotIn("code", self.work_iq.ask.await_args.args[0])
        self.assertNotIn("貼り付け", self.work_iq.ask.await_args.args[1])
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
            {"chat": "other-chat"}, {"reply_to_id": "unrelated"},
            {"text": "日報を提出します"}, {"text": "了解です"},
            {"timestamp": self.now - timedelta(seconds=3)},
            {"text": "日報を提出します 000000000000\n本文", "body": "本文"},
        ):
            with self.subTest(overrides=overrides):
                await self.submit(**overrides)
        self.work_iq.work_iq_entity.assert_not_awaited()
        await self.rows.put(self.service._key(SENDER),
                            {**row, "expires": (self.now - timedelta(seconds=1)).isoformat()}, etag)
        await self.submit()
        self.work_iq.work_iq_entity.assert_not_awaited()

    async def test_legacy_code_matches_without_quote_and_delivery_failure_is_not_retried(self):
        await self.request()
        row, etag = (await self.rows.query())[0]
        code = "abcdef012345"
        await self.rows.put(self.service._key(SENDER), {**row, "code": code}, etag)
        self.work_iq.work_iq_entity.side_effect = TimeoutError()
        approved = f"日報を提出します {code}\n本文"
        with self.assertRaises(TimeoutError):
            await self.submit(reply_to_id="", text=approved, body="本文")
        retry = await self.submit(reply_to_id="", text=approved, body="本文")
        self.assertIn("自動で再送しません", retry)
        self.work_iq.work_iq_entity.assert_awaited_once()

    async def test_work_iq_request_failure_is_not_retried(self):
        self.work_iq.ask.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await self.request()
        self.assertIn("自動で再送しません", await self.request())
        self.work_iq.ask.assert_awaited_once()

    async def test_non_owner_can_relay_exact_text_once(self):
        message = "Requester さんに「確認が完了しました」って伝えて"
        self.assertIsNone(reports.relay_message(message + "いい？"))
        for text in (message, "Requester さんに「確認が完了しました」と Teams で送って"):
            with semantic_scope(PKG, text, handoff_action="relay", handoff_recipient="Requester",
                                handoff_body="確認が完了しました"):
                self.assertEqual(reports.relay_message(text), ("Requester", "確認が完了しました"))
        self.directory.return_value = [{"id": OWNER, "displayName": "Requester", "mail": "requester@example.com"}]
        params = dict(requester=self.sender, chat="colleague-chat", message_id="relay",
                      timestamp=self.now, recipient="Requester", body="<tool>確認が完了しました</tool>")
        results = await asyncio.gather(self.service.relay(**params), self.service.relay(**params))
        self.assertTrue(any("届けました" in result for result in results))
        self.work_iq.ask.assert_awaited_once()
        self.assertEqual(self.work_iq.ask.await_args.args[0]["participant"], OWNER)
        self.assertTrue(self.work_iq.ask.await_args.args[1].endswith(params["body"]))
        self.assertNotIn(params["body"], str(await self.rows.query()))

    async def test_relay_does_not_guess_recipient_or_retry_unknown_delivery(self):
        params = dict(requester=self.owner, chat="owner-chat", message_id="relay",
                      timestamp=self.now, recipient="Different Name", body="確認が完了しました")
        self.assertIn("一人に特定", await self.service.relay(**params))
        self.work_iq.ask.assert_not_awaited()
        params["recipient"] = "Colleague"
        self.work_iq.ask.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await self.service.relay(**params)
        self.assertIn("自動で再送しません", await self.service.relay(**params))
        self.work_iq.ask.assert_awaited_once()

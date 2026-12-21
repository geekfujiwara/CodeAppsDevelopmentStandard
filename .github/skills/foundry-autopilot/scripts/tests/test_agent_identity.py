import base64
import json
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import unquote
from uuid import UUID

import httpx

PACKAGE = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"
overlay = ModuleType("identity_test_overlay")
overlay.__path__ = [str(PACKAGE)]
sys.modules[overlay.__name__] = overlay
interface = ModuleType("identity_test_overlay.agent_interface")
interface.AgentInterface = type("AgentInterface", (), {})
sys.modules[interface.__name__] = interface
from identity_test_overlay.teammate_agent import ManagedIdentityCredential, TeammateAgent
from identity_test_overlay.teams_notice import AgentChatError, Requester, resolve_requester
from identity_test_overlay.untrusted_content import guard_work_iq_write
from identity_test_overlay.semantic_intent import authorize_write
from overlay_fixtures import semantic_scope

AGENT = str(UUID(int=1))
MEMBER = str(UUID(int=2))
TENANT = str(UUID(int=3))
CHAT = "19:test@thread.v2"


class AgentIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def test_custom_skill_update_requires_current_owner_authorization(self):
        message = "このカスタムスキルを更新して"
        with semantic_scope(overlay.__name__, message, authorized=True):
            authorized = await authorize_write("update_custom_skill", {"name": "weekly-summary"})
            self.assertTrue(authorized)
            self.assertIsNone(guard_work_iq_write(
                "update_custom_skill", {}, message=message, channel="msteams",
                semantic_authorized=authorized,
            ))
            self.assertIsNotNone(guard_work_iq_write(
                "update_custom_skill", {}, message=message, channel="agents:email",
                semantic_authorized=authorized,
            ))
        self.assertIsNotNone(guard_work_iq_write(
            "update_custom_skill", {}, message=message, channel="msteams",
        ))

    async def test_direct_feedback_request_does_not_authorize_other_writes(self):
        message = "このフィードバックを登録してください。"
        with semantic_scope(overlay.__name__, message, authorized=True):
            authorized = await authorize_write("record_feedback", {})
            self.assertIsNone(guard_work_iq_write(
                "record_feedback", {}, message=message, channel="msteams", semantic_authorized=authorized,
            ))
        self.assertIsNotNone(guard_work_iq_write("create_calendar_event", {}, message=message, channel="msteams"))
        self.assertIsNotNone(guard_work_iq_write(
            "record_feedback", {}, message="フィードバックを登録してほしくない", channel="msteams",
        ))
        self.assertIsNotNone(guard_work_iq_write(
            "record_feedback", {}, message=message, channel="agents:email",
        ))

    async def test_token_exchange_accepts_only_agent_and_tenant(self):
        agent = object.__new__(TeammateAgent)
        auth = SimpleNamespace(exchange_token=AsyncMock())
        with patch.dict("os.environ", {
            "AGENTIC_USER_ID": AGENT,
            "CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID": TENANT,
        }, clear=True):
            for scope in ("https://graph.microsoft.com/.default", "api://workiq/.default",
                          "https://agent365.svc.cloud.microsoft/.default"):
                for subject, tenant, expected in ((AGENT, TENANT, True), (MEMBER, TENANT, False),
                                                  (AGENT, MEMBER, False)):
                    payload = base64.urlsafe_b64encode(
                        json.dumps({"oid": subject, "tid": tenant}).encode()
                    ).decode().rstrip("=")
                    candidate = f"header.{payload}.signature"
                    auth.exchange_token.return_value = SimpleNamespace(token=candidate)
                    actual = await agent._acquire_mcp_token(auth, "auth", object(), scope=scope)
                    self.assertEqual(actual, candidate if expected else None)
            auth.exchange_token.return_value = SimpleNamespace(token="not-a-jwt")
            self.assertIsNone(await agent._acquire_mcp_token(auth, "auth", object(), scope="scope"))

    async def test_missing_token_never_registers_unauthenticated_mcp(self):
        agent = object.__new__(TeammateAgent)
        agent._mcp_servers = [{"name": "server", "url": "https://example.test/mcp"}]
        agent._toolbox_endpoint = ""
        agent._acquire_mcp_token = AsyncMock(return_value=None)
        self.assertEqual(await agent._build_mcp_tools(None, None, None, include_teams=True), [])

    async def test_headless_never_uses_developer_credential(self):
        agent = object.__new__(TeammateAgent)
        agent._credential = SimpleNamespace(get_token=AsyncMock())
        self.assertIsNone(await agent._acquire_mcp_token(None, None, None, scope="scope"))
        agent._credential.get_token.assert_not_awaited()
        agent._credential = Mock(spec=ManagedIdentityCredential)
        agent._credential.get_token = AsyncMock(return_value=SimpleNamespace(token="agent-mi"))
        self.assertEqual(await agent._acquire_mcp_token(None, None, None, scope="scope"), "agent-mi")

    async def test_internal_non_owner_is_bound_to_verified_chat_roster(self):
        activity = SimpleNamespace(
            type="message", channel_id="msteams", id="message",
            from_property=SimpleNamespace(aad_object_id=MEMBER),
            conversation=SimpleNamespace(id=CHAT, conversation_type="personal"),
        )
        member = {"userId": MEMBER, "displayName": "Member", "email": "member@example.com",
                  "tenantId": TENANT, "roles": ["owner"]}

        def graph(request):
            path = unquote(request.url.path)
            if path.endswith("/me"):
                return httpx.Response(200, json={"id": AGENT})
            if path.endswith("/members"):
                return httpx.Response(200, json={"value": [member, {"userId": AGENT}]})
            return httpx.Response(200, json={"chatType": "oneOnOne"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(graph)) as client:
            requester = await resolve_requester(client, "agent-token", activity, AGENT, TENANT, {"example.com"})
            self.assertEqual(requester, Requester(MEMBER, "Member", "member@example.com"))
            member["roles"] = ["guest"]
            with self.assertRaises(AgentChatError):
                await resolve_requester(client, "agent-token", activity, AGENT, TENANT, {"example.com"})

    async def test_non_owner_tools_use_verified_requester_not_owner(self):
        agent = object.__new__(TeammateAgent)
        agent._custom_skills = None
        agent.schedule_client = None
        agent._model_provider = "not-azure"
        activity = SimpleNamespace(
            type="message", channel_id="msteams", id="message", text="予定の空き",
            from_property=SimpleNamespace(aad_object_id=MEMBER),
            conversation=SimpleNamespace(id=CHAT, conversation_type="personal"),
        )
        requester = Requester(MEMBER, "Member", "member@example.com")
        with (
            patch.dict("os.environ", {"TEAMMATE_OWNER_ID": AGENT, "AGENTIC_USER_ID": AGENT,
                                      "ORGANIZATION_INTERNAL_DOMAINS": "example.com",
                                      "TEAMMATE_OWNER_UPN": "owner@example.com"}, clear=True),
            patch("identity_test_overlay.reactions.enabled", return_value=False),
            patch("identity_test_overlay.calendar_availability.build_calendar_availability",
                  return_value=None) as calendar,
            patch("identity_test_overlay.calendar_writes.build_calendar_write_tools",
                  return_value=[]) as writes,
            patch("identity_test_overlay.mail_writes.build_mail_write_tools",
                  return_value=[]) as mail,
            patch("identity_test_overlay.teams_notice.build_requester_notice", return_value=None),
        ):
            tools = agent._build_custom_tools(
                SimpleNamespace(activity=activity), auth=object(), auth_handler_name="auth",
                verified_requester=requester,
            )
        self.assertIn("record_feedback", [tool.name for tool in tools])
        for builder in (calendar, writes, mail):
            self.assertEqual(builder.call_args.kwargs["owner"], MEMBER)
            self.assertEqual(builder.call_args.kwargs["owner_address"], requester.email)

    async def test_unverified_requester_cannot_register_schedule(self):
        agent = object.__new__(TeammateAgent)
        agent._custom_skills = None
        agent.schedule_client = Mock()
        agent._model_provider = "not-azure"
        activity = SimpleNamespace(
            type="message", channel_id="msteams", id="message", text="定期実行",
            from_property=SimpleNamespace(aad_object_id=MEMBER),
            conversation=SimpleNamespace(id=CHAT, conversation_type="personal"),
        )
        with (
            patch("identity_test_overlay.reactions.enabled", return_value=False),
            patch("identity_test_overlay.schedules.build_schedule_tools") as build,
        ):
            agent._build_custom_tools(SimpleNamespace(activity=activity))
        build.assert_not_called()


if __name__ == "__main__":
    unittest.main()

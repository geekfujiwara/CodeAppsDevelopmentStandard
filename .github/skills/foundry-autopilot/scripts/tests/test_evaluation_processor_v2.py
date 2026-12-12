from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"
_CANDIDATE_RUNTIME = Path(__file__).resolve().parents[5] / "src" / "hello_world_a365_agent"
RUNTIME_DIR = _CANDIDATE_RUNTIME if _CANDIDATE_RUNTIME.is_dir() else PKG_DIR


class FakeDataverse:
    enabled = True

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.posts: list[tuple[str, dict]] = []
        self.patches: list[tuple[str, str, dict]] = []
        self.claimed = True

    async def get(self, query: str) -> dict:
        self.queries.append(query)
        if "p_evaljobs" in query and "p_status eq 1" in query:
            return {"value": [{
                "@odata.etag": 'W/"7"',
                "p_evaljobid": "job-1",
                "p_agentkeys": "mol",
                "p_scope": 1,
                "p_rulekeys": "",
                "p_scopeids": '["turn-1"]',
                "p_attemptcount": 0,
                "p_maxattempts": 3,
            }]}
        if "p_evalturns" in query:
            return {"value": [{
                "p_evalturnid": "turn-row",
                "p_name": "turn-1",
                "p_agentkey": "mol",
                "p_query": "画像を使って資料を作って",
                "p_response": "資料を作成して共有しました",
                "p_toolcalls": '[{"name":"create_document","success":true}]',
                "p_occurredon": "2026-12-08T00:00:00+00:00",
                "p_actor": "Owner",
                "p_source": "chat",
                "p_conversationid": "conversation-1",
                "p_sessionid": "session-1",
                "p_inputtokens": 20,
                "p_outputtokens": 10,
                "p_durationms": 300,
            }]}
        if "p_evalrules" in query:
            return {"value": [{
                "p_rulekey": "task_adherence",
                "p_name": "Task adherence",
                "p_prompt": "要求を最後まで完了したか",
                "p_scoreguide": "5 = complete",
            }]}
        if "p_evalresults" in query:
            return {"value": []}
        if "p_evalconversations" in query:
            return {"value": []}
        if "p_evaltoolevents" in query:
            return {"value": [{
                "p_evaltooleventid": "event-row",
                "p_turnname": "turn-1",
                "p_toolcallid": "call-1",
                "p_toolname": "create_document",
                "p_status": 2,
                "p_attempt": 1,
                "p_durationms": 200,
                "p_errorclass": "",
                "p_argumenthash": "hash",
            }]}
        if any(table in query for table in (
            "p_aiteammatefeedbacks", "p_evalinsights", "p_evalkpis"
        )):
            return {"value": []}
        raise AssertionError(query)

    async def try_patch(
        self, entity_set: str, row_id: str, record: dict, *, etag: str | None
    ) -> bool:
        self.patches.append((entity_set, row_id, record))
        self.last_etag = etag
        return self.claimed

    async def patch(self, entity_set: str, row_id: str, record: dict) -> None:
        self.patches.append((entity_set, row_id, record))

    async def post(self, entity_set: str, record: dict) -> None:
        self.posts.append((entity_set, record))

    async def close(self) -> None:
        return None


def load_processor():
    package = types.ModuleType("evaluation_pkg")
    package.__path__ = [str(RUNTIME_DIR)]
    dataverse = types.ModuleType("evaluation_pkg.dataverse")
    dataverse.Dataverse = FakeDataverse
    dataverse.odata_literal = lambda value: value.replace("'", "''")
    sys.modules["evaluation_pkg"] = package
    sys.modules["evaluation_pkg.dataverse"] = dataverse
    spec = importlib.util.spec_from_file_location(
        "evaluation_pkg.evaluation_processor", RUNTIME_DIR / "evaluation_processor.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def judge_responses(prompt: str) -> str:
    if "Group the following bounded" in prompt:
        return json.dumps({
            "groups": [{
                "conversationId": "conversation-1",
                "turnNames": ["turn-1"],
                "method": "explicit",
                "confidence": 1.0,
                "reason": "明示会話ID",
                "requiresHumanReview": False,
            }]
        }, ensure_ascii=False)
    if "You analyze one bounded" in prompt:
        return json.dumps({
            "title": "履歴画像から資料作成",
            "intent": "画像を資料へ入れる",
            "outcome": "completed",
            "summary": "画像を利用した資料作成と共有が完了。",
            "risk": "none",
            "toolAnalysis": {
                "unnecessaryCalls": [],
                "failedCalls": [],
                "retryStorms": [],
                "fallbacks": [],
            },
            "proposals": [{
                "kind": "feedback",
                "title": "資料作成KPIを追加",
                "summary": "画像再利用から資料共有までの成功率を測る",
                "rationale": "成果物共有まで完了したため同系列の成功率を監視する",
                "confidence": 0.9,
                "evidenceRefs": ["turn-1"],
                "category": "資料作成",
                "targetComponent": "evaluation-hub",
            }],
        }, ensure_ascii=False)
    return json.dumps({
        "score": 5,
        "confidence": 0.95,
        "reason": "依頼を最後まで完了",
        "evidence": [{"kind": "response", "quote": "共有しました"}],
        "suggestions": [],
    }, ensure_ascii=False)


class EvaluationProcessorV2Tests(unittest.TestCase):
    def test_claims_v2_job_and_persists_result_conversation_and_feedback(self) -> None:
        module = load_processor()
        store = FakeDataverse()

        async def judge(prompt: str) -> str:
            return judge_responses(prompt)

        processor = module.EvaluationProcessor(
            judge=judge,
            prefix="p",
            agent_version="12",
            model_deployment="gpt-light",
            dataverse=store,
        )
        self.assertTrue(asyncio.run(processor.drain_once()))

        pending_query = next(
            query for query in store.queries
            if "p_evaljobs" in query and "p_status eq 1" in query
        )
        self.assertIn("p_processor eq 'evaluation-agent-v2'", pending_query)
        self.assertEqual(store.last_etag, 'W/"7"')
        self.assertTrue(any(
            entity == "p_evalresults" for entity, _ in store.posts
        ))
        self.assertTrue(any(
            entity == "p_evalconversations" for entity, _ in store.posts
        ))
        self.assertTrue(any(
            entity == "p_aiteammatefeedbacks" for entity, _ in store.posts
        ))
        terminal = [
            body
            for entity, row, body in store.patches
            if entity == "p_evaljobs" and row == "job-1" and body.get("p_status") == module.STATUS_DONE
        ]
        self.assertEqual(len(terminal), 1)

    def test_invalid_model_output_marks_job_failed(self) -> None:
        module = load_processor()
        store = FakeDataverse()

        async def judge(_prompt: str) -> str:
            return "not json"

        processor = module.EvaluationProcessor(
            judge=judge,
            prefix="p",
            agent_version="12",
            model_deployment="gpt-light",
            dataverse=store,
        )
        asyncio.run(processor.drain_once())
        terminal = [
            body
            for entity, row, body in store.patches
            if entity == "p_evaljobs" and row == "job-1" and body.get("p_status") == module.STATUS_FAILED
        ]
        self.assertEqual(len(terminal), 1)
        self.assertEqual(terminal[0]["p_errorclass"], "model-output")

    def test_legacy_worker_file_is_absent(self) -> None:
        self.assertFalse((RUNTIME_DIR / "evaluation_worker.py").exists())

    def test_odata_datetime_uses_z_suffix(self) -> None:
        module = load_processor()
        self.assertTrue(
            module._iso(datetime(2026, 12, 8, 9, tzinfo=timezone.utc)).endswith("Z")
        )


if __name__ == "__main__":
    unittest.main()

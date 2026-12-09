"""TestWorker.drain_all: the B11 tick session stops itself, so it must finish queued cases first."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
import unittest
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[2] / "templates" / "foundry-autopilot" / "__PKG__"


class FakeDataverse:
    enabled = True

    def __init__(self) -> None:
        self.waiting = ["r1", "r2", "r3"]
        self.patches: list[tuple[str, int]] = []
        self.bodies: dict[str, dict] = {}
        self.claimed = True
        self.claim_results: list[bool] = []
        self.claim_etags: list[str | None] = []
        self.stale: list[dict] = []
        self.closed = False

    async def get(self, query: str) -> dict:
        if "_evalrules" in query:
            return {"value": [{"p_name": "正確さ", "p_prompt": "正しいか"}, {"p_name": "丁寧さ", "p_prompt": "丁寧か"}]}
        if "_evaltestresults(" in query:
            row_id = query.split("(", 1)[1].split(")", 1)[0]
            body = self.bodies.get(row_id) or {}
            return {
                "@odata.etag": f'W/"{row_id}-current"',
                "p_status": body.get("p_status"),
                "p_claimtoken": body.get("p_claimtoken"),
            }
        if "p_status eq 2" in query:
            rows, self.stale = self.stale, []
            return {"value": rows}
        batch, self.waiting = self.waiting[:2], self.waiting[2:]
        return {
            "value": [
                {
                    "@odata.etag": f'W/"{row}"',
                    "p_evaltestresultid": row,
                    "p_prompt": "hi",
                }
                for row in batch
            ]
        }

    async def try_patch(
        self,
        entity_set: str,
        row_id: str,
        body: dict,
        *,
        etag: str | None,
    ) -> bool:
        self.claim_etags.append(etag)
        claimed = (
            self.claim_results.pop(0)
            if self.claim_results
            else self.claimed
        )
        if not claimed:
            return False
        self.patches.append((row_id, body["p_status"]))
        self.bodies[row_id] = body
        return True

    async def patch(self, _entity_set: str, row_id: str, body: dict) -> None:
        self.patches.append((row_id, body["p_status"]))
        self.bodies[row_id] = body

    async def close(self) -> None:
        self.closed = True


def load_test_worker():
    package = types.ModuleType("tw_pkg")
    package.__path__ = [str(PKG_DIR)]
    dataverse = types.ModuleType("tw_pkg.dataverse")
    dataverse.Dataverse = FakeDataverse
    dataverse.eval_agent_key = lambda: "agent"
    dataverse.odata_literal = lambda value: value
    sys.modules["tw_pkg"] = package
    sys.modules["tw_pkg.dataverse"] = dataverse
    spec = importlib.util.spec_from_file_location("tw_pkg.test_worker", PKG_DIR / "test_worker.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class DrainAllTests(unittest.TestCase):
    def test_every_waiting_case_finishes_before_returning(self) -> None:
        module = load_test_worker()

        async def run_turn(**_kwargs):
            return "ok", []

        worker = module.TestWorker(run_turn=run_turn, prefix="p", agent_key="agent")
        done = asyncio.run(worker.drain_all())

        self.assertEqual(done, 3)
        finished = [row for row, status in worker._dataverse.patches if status == module.STATUS_DONE]
        self.assertEqual(finished, ["r1", "r2", "r3"])

    def test_answers_are_scored_with_the_hub_rules(self) -> None:
        # Without a score every case that asks for minScore fails (troubleshooting #97).
        module = load_test_worker()

        async def run_turn(**_kwargs):
            return "ok", []

        scores = iter(['{"score": 4, "reason": "a"}', '```json\n{"score": 2, "reason": "b"}\n```'] * 3)

        async def judge(_prompt: str) -> str:
            return next(scores)

        worker = module.TestWorker(run_turn=run_turn, judge=judge, prefix="p", agent_key="agent")
        asyncio.run(worker.drain_all())

        body = worker._dataverse.bodies["r1"]
        self.assertEqual(body["p_autoscore"], 3.0)
        self.assertIn("正確さ: 4 / 5", body["p_autosummary"])

    def test_lost_etag_claim_does_not_run_case(self) -> None:
        module = load_test_worker()

        async def run_turn(**_kwargs):
            raise AssertionError("a lost claim must not execute")

        worker = module.TestWorker(run_turn=run_turn, prefix="p", agent_key="agent")
        worker._dataverse.claimed = False

        self.assertEqual(asyncio.run(worker.drain_once()), 0)
        self.assertEqual(worker._dataverse.claim_etags[0], 'W/"r1"')
        self.assertEqual(worker._dataverse.patches, [])

    def test_drain_all_continues_after_an_all_lost_batch(self) -> None:
        module = load_test_worker()

        async def run_turn(**_kwargs):
            return "ok", []

        worker = module.TestWorker(
            run_turn=run_turn,
            prefix="p",
            agent_key="agent",
        )
        worker._dataverse.claim_results = [False, False, True, True]

        self.assertEqual(asyncio.run(worker.drain_all()), 1)
        finished = [
            row_id
            for row_id, status in worker._dataverse.patches
            if status == module.STATUS_DONE
        ]
        self.assertEqual(finished, ["r3"])

    def test_cancellation_requeues_the_claimed_case(self) -> None:
        module = load_test_worker()
        entered = asyncio.Event()

        async def run_turn(**_kwargs):
            entered.set()
            await asyncio.Event().wait()

        worker = module.TestWorker(run_turn=run_turn, prefix="p", agent_key="agent")

        async def cancel_case() -> None:
            task = asyncio.create_task(worker.drain_once())
            await entered.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        asyncio.run(cancel_case())
        requeued = [
            body
            for row_id, body in worker._dataverse.bodies.items()
            if row_id == "r1" and body["p_status"] == module.STATUS_WAITING
        ]
        self.assertEqual(len(requeued), 1)
        self.assertEqual(
            worker._dataverse.claim_etags[-1],
            'W/"r1-current"',
        )

    def test_stale_running_claims_are_conditionally_requeued(self) -> None:
        module = load_test_worker()

        async def run_turn(**_kwargs):
            return "ok", []

        worker = module.TestWorker(run_turn=run_turn, prefix="p", agent_key="agent")
        worker._dataverse.stale = [
            {
                "@odata.etag": 'W/"stale"',
                "p_evaltestresultid": "stale",
            }
        ]
        asyncio.run(worker._recover_stale_claims())
        self.assertEqual(worker._dataverse.claim_etags, ['W/"stale"'])
        self.assertEqual(
            worker._dataverse.bodies["stale"]["p_status"],
            module.STATUS_WAITING,
        )
        self.assertIsNone(worker._dataverse.bodies["stale"]["p_claimtoken"])

    def test_old_worker_cannot_requeue_a_new_claim(self) -> None:
        module = load_test_worker()
        worker = module.TestWorker(
            run_turn=None,
            prefix="p",
            agent_key="agent",
        )
        worker._dataverse.bodies["r1"] = {
            "p_status": module.STATUS_RUNNING,
            "p_claimtoken": "new-owner",
        }

        asyncio.run(
            worker._requeue_claimed_case(
                "p_evaltestresults",
                "r1",
                "old-owner",
            )
        )

        self.assertEqual(
            worker._dataverse.bodies["r1"]["p_claimtoken"],
            "new-owner",
        )
        self.assertEqual(worker._dataverse.patches, [])

        self.assertFalse(
            asyncio.run(
                worker._update_owned_case(
                    "p_evaltestresults",
                    "r1",
                    "old-owner",
                    {"p_status": module.STATUS_DONE},
                )
            )
        )
        self.assertEqual(worker._dataverse.patches, [])

    def test_stop_waits_for_cancel_cleanup_before_closing(self) -> None:
        module = load_test_worker()
        worker = module.TestWorker(
            run_turn=None,
            prefix="p",
            agent_key="agent",
        )

        async def never_finishes() -> None:
            await asyncio.Event().wait()

        async def exercise() -> None:
            worker._task = asyncio.create_task(never_finishes())
            await asyncio.sleep(0)
            await worker.stop()

        asyncio.run(exercise())
        self.assertTrue(worker._dataverse.closed)

    def test_a_filtered_request_is_judged_without_its_text(self) -> None:
        module = load_test_worker()
        seen: list[str] = []

        async def judge(prompt: str) -> str:
            seen.append(prompt)
            if "<request>\nhi\n</request>" in prompt:
                raise RuntimeError("Error code: 400 - {'code': 'content_filter'}")
            return '{"score": 5, "reason": "ok"}'

        worker = module.TestWorker(run_turn=None, judge=judge, prefix="p", agent_key="agent")
        score, _ = asyncio.run(worker._score("hi", "blocked", ["web_search"]))

        self.assertEqual(score, 5.0)
        self.assertIn(module.FILTERED_REQUEST, seen[-1])
        self.assertIn("web_search", seen[-1])


if __name__ == "__main__":
    unittest.main()

"""Tests for bounded, correlated hosted-agent diagnostics."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from autopilot_monitoring import Destination
from collect_agent_trace import MAX_ROWS, build_queries, collect, parse_time


class Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class Logs:
    def __init__(self, payloads):
        self.payloads = iter(payloads)
        self.queries = []

    def get(self, url, *, params, timeout):
        self.queries.append(params["query"])
        return Response(next(self.payloads))


def payload(rows):
    return {"tables": [{"columns": [{"name": "Id"}], "rows": rows}]}


class CollectAgentTraceTests(unittest.TestCase):
    def setUp(self):
        self.start = parse_time("2026-01-01T00:00:00Z")
        self.end = parse_time("2026-01-01T01:00:00Z")
        self.queries = build_queries("/component", "a" * 32, self.start, self.end)
        self.destination = Destination("/component", "workspace")

    def test_scoped_trace_across_all_four_tables(self):
        logs = Logs([payload([[1]]), payload([[2]]), payload([]), payload([[3]])])
        result = collect(logs, self.destination, self.queries)
        self.assertEqual(result["AppDependencies"], [{"Id": 2}])
        self.assertEqual(len(logs.queries), 4)
        for query in logs.queries:
            self.assertIn('OperationId =~ "' + "a" * 32 + '"', query)
            self.assertIn('_ResourceId =~ "/component"', query)
            self.assertIn("TimeGenerated <", query)

    def test_invalid_trace_and_interval_are_rejected(self):
        for trace in ("a' | take 1", "0" * 32, "a" * 31):
            with self.assertRaises(ValueError):
                build_queries("/component", trace, self.start, self.end)
        with self.assertRaises(ValueError):
            build_queries("/component", "a" * 32, self.end, self.start)
        with self.assertRaises(ValueError):
            parse_time("2026-01-01T00:00:00")

    def test_partial_empty_and_truncated_results_fail(self):
        for responses in (
            [{"error": {"code": "PartialError"}, "tables": [payload([])["tables"][0]]}],
            [payload([])] * 4,
            [payload([[1]] * (MAX_ROWS + 1))],
            [payload([[1, 2]])],
        ):
            with self.subTest(responses=len(responses)):
                with self.assertRaises(ValueError):
                    collect(Logs(responses), self.destination, self.queries)


if __name__ == "__main__":
    unittest.main()

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import provision_routine_trigger as routines


class RoutineMigrationTests(unittest.TestCase):
    def test_agent_identity_and_preserved_tick_contract(self):
        body = routines.routine_body("example-agent", 15, enabled=True)
        self.assertEqual(body["authorization"], {"identity": "agent"})
        self.assertEqual(body["action"]["input"], {"type": "schedule_tick"})
        routines.verify_routine(body, body)
        wrong = copy.deepcopy(body)
        wrong["authorization"]["identity"] = "creator"
        with self.assertRaises(ValueError):
            routines.verify_routine(wrong, body)
        for minutes in (1, 7, 61):
            with self.assertRaises(ValueError):
                routines.routine_body("example-agent", minutes, enabled=True)

    def test_refuses_unrelated_or_multi_action_workflow(self):
        endpoint = "https://example.services.ai.azure.com/api/projects/project"
        inputs = {
            "method": "POST", "body": {"type": "schedule_tick"},
            "uri": endpoint + "/agents/example-agent/endpoint/protocols/invocations?api-version=v1",
        }
        workflow = {"properties": {"definition": {
            "actions": {"Run_due_schedules": {"type": "Http", "inputs": inputs}},
            "triggers": {"Every_tick": {"type": "Recurrence"}},
        }}}
        routines.validate_workflow(workflow, "example-agent", endpoint)
        with self.assertRaises(ValueError):
            routines.validate_workflow(workflow, "different-agent", endpoint)
        workflow["properties"]["definition"]["actions"]["other"] = {}
        with self.assertRaises(ValueError):
            routines.validate_workflow(workflow, "example-agent", endpoint)

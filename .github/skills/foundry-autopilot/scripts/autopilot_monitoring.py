"""Resolve the selected project's Application Insights connection and query synthetic turn evidence."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

ARM = "https://management.azure.com"
LOGS = "https://api.loganalytics.io"
CONNECTION_VERSION = "2025-09-01"
RESOURCE_PREFIX = r"/subscriptions/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}/resourceGroups/[\w.()-]+/providers/"
COMPONENT_ID = re.compile(RESOURCE_PREFIX + r"Microsoft\.Insights/components/[\w.-]+", re.I)
WORKSPACE_ID = re.compile(RESOURCE_PREFIX + r"Microsoft\.OperationalInsights/workspaces/[\w.-]+", re.I)
MARKER = r"accept-[0-9a-f]{32}-[a-z][a-z0-9-]{0,40}"
PHASES = {"received", "processing_failed", "reply_failed", "reply_submitted", "completed"}
FAULT_SIGNALS = {
    "model-parameter-rejected": "reasoning.effort",
    "delegated-consent-required": "AADSTS65001",
    "identity-disabled": "AADSTS7000112",
    "copilot-turn-timeout": "Copilot SDK turn timed out",
    "mcp-token-exchange-failed": "Delegated MCP token exchange failed",
    "resource-access-denied": "accessDenied",
}


def project_resource_id(env: dict[str, str]) -> str:
    subscription = str(UUID(env["AZURE_SUBSCRIPTION_ID"]))
    group, account, project = (env[key] for key in ("AZURE_RESOURCE_GROUP", "AZURE_AI_ACCOUNT", "AZURE_AI_PROJECT"))
    if not all(re.fullmatch(r"[\w.()-]+", value, re.ASCII) for value in (group, account, project)):
        raise ValueError("Invalid resource group, account or project name.")
    return (f"/subscriptions/{subscription}/resourceGroups/{group}/providers/"
            f"Microsoft.CognitiveServices/accounts/{account}/projects/{project}")


def select_connection(arm, project: str) -> dict | None:
    response = arm.get(f"{ARM}{project}/connections", params={"api-version": CONNECTION_VERSION}, timeout=60)
    response.raise_for_status()
    payload = response.json()
    if payload.get("nextLink") or payload.get("@odata.nextLink"):
        raise ValueError("Application Insights connection inventory is incomplete; no default was inferred.")
    matches = [item for item in payload["value"]
               if item.get("properties", {}).get("category", "").casefold() == "appinsights"]
    defaults = [item for item in matches if item["properties"].get("isDefault") is True]
    chosen = defaults or matches
    if len(chosen) > 1:
        raise ValueError("The project's Application Insights connection is ambiguous; confirm the default.")
    return chosen[0] if chosen else None


@dataclass(frozen=True)
class Destination:
    component_id: str
    workspace_guid: str

    @classmethod
    def from_component(cls, arm, identifier: str) -> tuple[Destination, dict]:
        if not COMPONENT_ID.fullmatch(identifier):
            raise ValueError("Application Insights target must be an ARM component resource ID.")
        response = arm.get(f"{ARM}{identifier}", params={"api-version": "2020-02-02"}, timeout=60)
        response.raise_for_status()
        properties = response.json()["properties"]
        workspace = properties.get("WorkspaceResourceId") or ""
        if not WORKSPACE_ID.fullmatch(workspace):
            raise ValueError("The selected Application Insights component has no Log Analytics workspace.")
        response = arm.get(f"{ARM}{workspace}", params={"api-version": "2023-09-01"}, timeout=60)
        response.raise_for_status()
        return cls(identifier, str(UUID(response.json()["properties"]["customerId"]))), properties

    @classmethod
    def from_project(cls, arm, project: str) -> Destination:
        connection = select_connection(arm, project)
        if connection is None or connection["properties"].get("authType") != "ProjectManagedIdentity":
            raise ValueError("Project monitoring is not ready; run publish_foundry_autopilot.py --monitor-only first.")
        destination, _ = cls.from_component(arm, connection["properties"]["target"])
        return destination

    def trace_scope(self, since: datetime) -> str:
        timestamp = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        return (f"AppTraces | where _ResourceId =~ {json.dumps(self.component_id)} "
                f"and TimeGenerated >= datetime({timestamp}) ")

    def query_rows(self, logs, query: str) -> list:
        response = logs.get(f"{LOGS}/v1/workspaces/{self.workspace_guid}/query",
                            params={"query": query}, timeout=60)
        response.raise_for_status()
        result = response.json()
        if result.get("error") or len(result.get("tables", [])) != 1:
            raise ValueError("Application Insights returned a partial or invalid query result.")
        return result["tables"][0]["rows"]

    def traces(self, logs, *, run_id: str, since: datetime) -> dict[str, dict[str, int]]:
        if not re.fullmatch(r"accept-[0-9a-f]{32}", run_id):
            raise ValueError("Expected a synthetic acceptance run ID.")
        phases_pattern = "received|processing_failed|reply_failed|reply_submitted|turn completed"
        query = (
            self.trace_scope(since) +
            f'| extend Marker=extract(@"^Acceptance (?:{phases_pattern}): ({MARKER})$", 1, Message), '
            f'Stage=extract(@"^Acceptance ({phases_pattern}):", 1, Message) '
            f"| where Marker startswith {json.dumps(run_id + '-')} "
            '| extend Phase=iff(Stage == "turn completed", "completed", Stage) '
            "| summarize TraceCount=count() by Marker, Phase"
        )
        phases: dict[str, dict[str, int]] = {}
        for marker, phase, count in self.query_rows(logs, query):
            if not (re.fullmatch(MARKER, marker) and marker.startswith(run_id + "-")
                    and phase in PHASES and isinstance(count, int) and count > 0):
                raise ValueError("Unexpected synthetic trace output from Application Insights.")
            phases.setdefault(marker, {})[phase] = count
        return phases

    def fault_signals(self, logs, *, marker: str, since: datetime) -> dict[str, int]:
        if not re.fullmatch(MARKER, marker):
            raise ValueError("Expected a synthetic acceptance marker.")
        events = [f"Acceptance {phase}: {marker}"
                  for phase in ("received", "processing_failed", "reply_failed", "reply_submitted", "turn completed")]
        selected = ", ".join(json.dumps(event) for event in events)
        tests = ", ".join(f"Message contains {json.dumps(text)}, {json.dumps(label)}"
                          for label, text in FAULT_SIGNALS.items())
        scope = self.trace_scope(since)
        query = (f"let syntheticOperations = {scope}| where Message in ({selected}) "
                 "| where isnotempty(OperationId) | distinct OperationId; "
                 f"{scope}| where OperationId in (syntheticOperations) "
                 f'| extend Signal=case({tests}, "") | where isnotempty(Signal) '
                 "| summarize Count=count() by Signal")
        signals = {}
        for label, count in self.query_rows(logs, query):
            if label not in FAULT_SIGNALS or not isinstance(count, int) or count <= 0:
                raise ValueError("Unexpected diagnostic signal output from Application Insights.")
            signals[label] = count
        return signals

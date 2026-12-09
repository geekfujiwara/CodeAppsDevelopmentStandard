"""Verify a Fabric Ontology MCP endpoint and exercise an ERP business query."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any


def fabric_token() -> str:
    if os.name == "nt":
        if not (shutil.which("az") or shutil.which("az.cmd")):
            raise RuntimeError("Azure CLI (az) is not available on PATH")
        command = [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "& az account get-access-token --resource https://api.fabric.microsoft.com "
            "--query accessToken -o tsv",
        ]
    else:
        command = [
            "az",
            "account",
            "get-access-token",
            "--resource",
            "https://api.fabric.microsoft.com",
            "--query",
            "accessToken",
            "-o",
            "tsv",
        ]
    completed = subprocess.run(command, check=True, capture_output=True, text=True)
    value = completed.stdout.strip()
    if not value:
        raise RuntimeError("Azure CLI returned no Fabric access token")
    return value


def parse_sse_or_json(text: str) -> dict[str, Any]:
    stripped = text.strip()
    if stripped.startswith("{"):
        return json.loads(stripped)
    events = []
    current: list[str] = []
    for line in text.splitlines():
        if line.startswith("data:"):
            current.append(line[5:].lstrip())
        elif not line.strip() and current:
            raw = "\n".join(current)
            if raw != "[DONE]":
                events.append(json.loads(raw))
            current = []
    if current:
        raw = "\n".join(current)
        if raw != "[DONE]":
            events.append(json.loads(raw))
    if not events:
        raise ValueError(f"response did not contain JSON or SSE data: {text[:300]}")
    return events[-1]


def tool_text(result: dict[str, Any]) -> str:
    content = result.get("content", [])
    values = []
    for item in content:
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            values.append(item["text"])
    if values:
        return "\n".join(values)
    return json.dumps(result, ensure_ascii=False)


def text_arguments(tool: dict[str, Any], question: str) -> dict[str, Any] | None:
    schema = tool.get("inputSchema", {})
    required = schema.get("required", [])
    properties = schema.get("properties", {})
    if len(required) != 1:
        return None
    value = properties.get(required[0], {})
    if value.get("type") == "string":
        return {required[0]: question}
    if value.get("type") == "array" and value.get("items", {}).get("type") == "string":
        return {required[0]: [question]}
    return None


class Client:
    def __init__(self, endpoint: str, bearer: str) -> None:
        self.endpoint = endpoint
        self.bearer = bearer
        self.session_id: str | None = None
        self.request_id = 1

    def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.bearer}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json; charset=utf-8",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                raw = response.read().decode("utf-8")
                self.session_id = response.headers.get("Mcp-Session-Id", self.session_id)
                return parse_sse_or_json(raw) if raw else {}
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"MCP HTTP {error.code}: {body[:1200]}") from error

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": self.request_id,
            "method": method,
            "params": params or {},
        }
        self.request_id += 1
        return self.post(payload)

    def initialize(self) -> dict[str, Any]:
        body = self.call(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "fabric-iq-erp-demo", "version": "1.0.0"},
            },
        )
        if "error" not in body:
            self.post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        return body

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return self.call("tools/call", {"name": name, "arguments": arguments})


def contains_number(text: str, expected: str) -> bool:
    expected_decimal = Decimal(expected)
    tokens = []
    for match in re.finditer(
        r"(?<![0-9A-Za-z_.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![0-9A-Za-z_.])",
        text,
    ):
        tokens.append(Decimal(match.group(0).replace(",", "")))
    return expected_decimal in tokens


def contains_relationship_terms(text: str) -> bool:
    normalized = text.lower()
    return all(
        term in normalized
        for term in ("salesorder", "customer", "customerkey", "salesorderline", "salesorderkey")
    )


def verify(
    workspace_id: str,
    ontology_id: str,
    question: str,
    *,
    expected_entities: int = 6,
    expected_order_count: int = 32,
    expected_total_due_jpy: str = "143445539.19",
    relationship_question: str = (
        "SalesOrder と Customer の CustomerKey 関係、および "
        "SalesOrderLine と SalesOrder の SalesOrderKey 関係を教えてください。"
    ),
) -> dict[str, Any]:
    endpoint = (
        "https://api.fabric.microsoft.com/v1/mcp/dataPlane/"
        f"workspaces/{workspace_id}/items/{ontology_id}/ontologyEndpoint"
    )
    client = Client(endpoint, fabric_token())
    initialized = client.initialize()
    report: dict[str, Any] = {
        "status": "failed",
        "endpoint": endpoint,
        "initialized": initialized,
    }
    if initialized.get("error"):
        return report
    tools_response = client.call("tools/list")
    report["toolsResponse"] = tools_response
    tools = tools_response.get("result", {}).get("tools", [])
    report["tools"] = [tool.get("name") for tool in tools]
    list_tool = next(
        (
            tool
            for name in ("list_ontology_entities", "list_ontology_entity_types")
            for tool in tools
            if tool.get("name") == name
        ),
        None,
    )
    if list_tool:
        list_response = client.call_tool(str(list_tool["name"]), {})
        report["entityTypes"] = tool_text(list_response.get("result", {}))
    else:
        report["entityTypes"] = ""

    search_tool = next(
        (
            tool
            for name in ("ask_ontology", "search_ontology")
            for tool in tools
            if tool.get("name") == name
        ),
        None,
    )
    if search_tool is None:
        return report
    arguments = text_arguments(search_tool, question)
    if arguments is None:
        report["searchStatus"] = "not-tested"
        report["searchInputSchema"] = search_tool.get("inputSchema")
        return report
    search_response = client.call_tool(str(search_tool["name"]), arguments)
    report["searchResponse"] = search_response
    report["searchText"] = tool_text(search_response.get("result", {}))
    relationship_arguments = text_arguments(search_tool, relationship_question)
    if relationship_arguments is None:
        report["relationshipStatus"] = "not-tested"
        report["status"] = "failed"
        return report
    relationship_response = client.call_tool(str(search_tool["name"]), relationship_arguments)
    report["relationshipResponse"] = relationship_response
    report["relationshipText"] = tool_text(relationship_response.get("result", {}))
    is_error = search_response.get("error") or search_response.get("result", {}).get("isError")
    failures = []
    try:
        entity_payload = json.loads(report["entityTypes"])
        actual_entities = len(entity_payload.get("values", []))
    except (json.JSONDecodeError, TypeError, AttributeError):
        actual_entities = -1
    report["expectedEntities"] = expected_entities
    report["actualEntities"] = actual_entities
    if actual_entities != expected_entities:
        failures.append(f"entity count {actual_entities} != {expected_entities}")
    if not contains_number(report["searchText"], str(expected_order_count)):
        failures.append(f"order count {expected_order_count} not returned")
    if not contains_number(report["searchText"], expected_total_due_jpy):
        failures.append(f"TotalDueJPY {expected_total_due_jpy} not returned")
    if (
        relationship_response.get("error")
        or relationship_response.get("result", {}).get("isError")
        or not contains_relationship_terms(report["relationshipText"])
    ):
        failures.append("ontology relationship query did not return the expected entity/key terms")
    report["validationFailures"] = failures
    report["status"] = "verified" if not is_error and not failures else "failed"
    return report


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--ontology-id", required=True)
    parser.add_argument(
        "--question",
        default="受注件数と受注額 JPY の合計を教えてください。",
    )
    parser.add_argument("--expected-entities", type=int, default=6)
    parser.add_argument("--expected-order-count", type=int, default=32)
    parser.add_argument("--expected-total-due-jpy", default="143445539.19")
    parser.add_argument(
        "--relationship-question",
        default=(
            "SalesOrder と Customer の CustomerKey 関係、および "
            "SalesOrderLine と SalesOrder の SalesOrderKey 関係を教えてください。"
        ),
    )
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    report = verify(
        args.workspace_id,
        args.ontology_id,
        args.question,
        expected_entities=args.expected_entities,
        expected_order_count=args.expected_order_count,
        expected_total_due_jpy=args.expected_total_due_jpy,
        relationship_question=args.relationship_question,
    )
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())

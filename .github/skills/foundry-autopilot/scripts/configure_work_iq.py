#!/usr/bin/env python3
"""Verify the Work IQ pilot, or stage its full Foundry catalog without changing tenant policy."""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

from requests import RequestException

from grant_agent_graph_scopes import GRAPH, GRAPH_SCOPE, service_principals
from scaffold_ai_teammate import load_dotenv

ARM = "https://management.azure.com"
FOUNDRY_SCOPE = "https://ai.azure.com/.default"
WORK_IQ_APP_ID = "fdcc1f02-fc51-4226-8753-f668596af7f7"
WORK_IQ_ENDPOINT = "https://workiq.svc.cloud.microsoft/mcp"
WORK_IQ_PERMISSION = "WorkIQAgent.Ask"
API = "?api-version=v1"
READ_TOOLS = {"fetch", "fetch_blob"}
REQUIRED_RUNTIME_TOOLS = READ_TOOLS | {"ask", "create_entity", "delete_entity"}
RUNTIME_READ_TOOLS = READ_TOOLS | {
    "ask", "call_function", "discover", "get_schema", "list_agents", "retrieve", "search_paths",
}
RUNTIME_WRITE_TOOLS = {"create_entity", "delete_entity", "do_action", "update_entity"}
RUNTIME_APPROVAL = {"never": {"tool_names": sorted(RUNTIME_READ_TOOLS)},
                    "always": {"tool_names": sorted(RUNTIME_WRITE_TOOLS)}}


def work_iq_resource(graph) -> dict:
    resources = service_principals(graph, "appId", WORK_IQ_APP_ID, "id,accountEnabled,oauth2PermissionScopes")
    if len(resources) != 1 or resources[0].get("accountEnabled") is not True:
        raise ValueError("The Microsoft Work IQ service principal is not uniquely enabled.")
    if not any(scope.get("isEnabled") and scope.get("value") == WORK_IQ_PERMISSION
               for scope in resources[0]["oauth2PermissionScopes"]):
        raise ValueError("The WorkIQAgent.Ask delegated scope is not published.")
    return resources[0]


class WorkIQ:
    def __init__(self, env: dict[str, str]):
        project = env["FOUNDRY_PROJECT_ENDPOINT"].rstrip("/")
        expected = f"https://{env['AZURE_AI_ACCOUNT']}.services.ai.azure.com/api/projects/{env['AZURE_AI_PROJECT']}"
        if project != expected:
            raise ValueError("The Foundry endpoint does not match the confirmed project.")
        name = f"{env['AGENT_NAME']}-work-iq"
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name):
            raise ValueError("Invalid Work IQ connection name.")
        self.name = name
        sub, group, account, proj = (
            quote(env[k], safe="") for k in ("AZURE_SUBSCRIPTION_ID", "AZURE_RESOURCE_GROUP",
                                            "AZURE_AI_ACCOUNT", "AZURE_AI_PROJECT")
        )
        self.connections = (f"{ARM}/subscriptions/{sub}/resourceGroups/{group}/providers/"
                            f"Microsoft.CognitiveServices/accounts/{account}/projects/{proj}/connections")
        self.connection = f"{self.connections}/{name}?api-version=2025-04-01-preview"
        self.toolbox = f"{project}/toolboxes/{name}"
        self.runtime_toolbox = f"{project}/toolboxes/{name}-runtime"
        self.properties = {"authType": "UserEntraToken", "category": "RemoteTool", "target": WORK_IQ_ENDPOINT,
                           "audience": WORK_IQ_APP_ID, "isSharedToAll": False}
        self.tool = {"type": "mcp", "server_label": "workiq", "server_url": WORK_IQ_ENDPOINT,
                     "project_connection_id": name, "allowed_tools": sorted(READ_TOOLS), "require_approval": "never"}

    def check_connection(self, arm) -> None:
        response = arm.get(self.connection, timeout=60)
        response.raise_for_status()
        properties = response.json()["properties"]
        keys = ("authType", "category", "target")
        if any(properties.get(key) != self.properties[key] for key in keys) or properties.get("isSharedToAll"):
            raise ValueError("Unexpected Work IQ connection type, target, or sharing.")
        metadata = properties.get("metadata") or {}
        if WORK_IQ_APP_ID not in (properties.get("audience"), metadata.get("Audience"), metadata.get("TokenAudience")):
            raise ValueError("The connection audience is not the first-party Work IQ application.")

    def check_toolbox(self, ai) -> str:
        response = ai.get(self.toolbox + API, timeout=60)
        response.raise_for_status()
        version = str(response.json()["default_version"])
        response = ai.get(f"{self.toolbox}/versions/{quote(version, safe='')}{API}", timeout=60)
        response.raise_for_status()
        tools = response.json()["tools"]
        if len(tools) != 1 or set(tools[0].get("allowed_tools") or []) != READ_TOOLS or any(
            tools[0].get(key) != self.tool[key] for key in ("type", "server_label", "project_connection_id", "server_url")
        ):
            raise ValueError("The Work IQ toolbox does not match the exact read-only tools and connection.")
        return version

    def call(self, ai, tool: str, arguments: dict, *, runtime_version: str | None = None) -> dict:
        if tool not in READ_TOOLS:
            raise ValueError("Work IQ acceptance only calls read tools.")
        toolbox = self.toolbox
        if runtime_version is not None:
            if not re.fullmatch(r"[1-9][0-9]*", runtime_version):
                raise ValueError("Invalid pinned Work IQ runtime toolbox version.")
            toolbox = self.runtime_toolbox
        response = ai.post(f"{toolbox}/mcp{API}", timeout=60, allow_redirects=False, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": f"workiq___{tool}", "arguments": arguments},
        })
        if response.status_code != 200:
            raise ValueError(f"Foundry Work IQ {tool} returned HTTP {response.status_code}.")
        packet = response.json()
        if "error" in packet:
            raise ValueError(f"Foundry Work IQ {tool} failed with MCP code {packet['error'].get('code')}.")
        result = packet["result"]
        payload = result.get("structuredContent")
        if not payload:
            content = result.get("content") or []
            if len(content) != 1 or content[0].get("type") != "text":
                raise ValueError(f"Work IQ {tool} returned no structured result.")
            try:
                payload = json.loads(content[0]["text"])
            except json.JSONDecodeError as error:
                raise ValueError(f"Work IQ {tool} returned a non-JSON tool result.") from error
        if not isinstance(payload, dict) or result.get("isError"):
            status = payload.get("statusCode") if isinstance(payload, dict) else None
            raise ValueError(f"Work IQ {tool} reported a tool error (status {status}).")
        return payload

    def fetch(self, ai, paths: list[str], *, runtime_version: str | None = None) -> list[dict]:
        results = self.call(
            ai, "fetch", {"entityUrls": paths}, runtime_version=runtime_version,
        ).get("results") or []
        if len(results) != len(paths) or any(row.get("statusCode") != 200 for row in results):
            statuses = [row.get("statusCode") for row in results]
            raise ValueError(f"Work IQ did not complete every exact read. Path results: {statuses}.")
        return [row["data"] for row in results]

    def teams_oauth_plan(self, arm, resource: dict, owner: str) -> dict:
        self.check_connection(arm)
        scope, = [entry for entry in resource["oauth2PermissionScopes"]
                  if entry.get("isEnabled") and entry.get("value") == WORK_IQ_PERMISSION]
        return {
            "appName": self.name + "-user-consent", "appAudience": "AzureADMyOrg",
            "assignedPrincipalId": owner, "adminConsentRequired": scope.get("type") == "Admin",
            "consentType": "Principal", "workIqResourceAppId": WORK_IQ_APP_ID, "delegatedScope": WORK_IQ_PERMISSION,
            "projectConnection": self.connections + "/" + self.name + "-oauth",
            "authType": "OAuth2", "target": WORK_IQ_ENDPOINT, "preservePilot": True,
            "tenantPolicyChanged": False, "tenantWideConsent": False,
        }

    def runtime_catalog(
        self, arm, ai, *, apply: bool, expected_hash: str | None, disable_approval: bool = False,
    ) -> tuple[str, list[str]] | None:
        self.check_connection(arm)
        approval = "never" if disable_approval else RUNTIME_APPROVAL
        tool = {**self.tool, "allowed_tools": [], "require_approval": approval}
        response = ai.get(self.runtime_toolbox + API, timeout=60)
        current = None
        if response.status_code != 404:
            response.raise_for_status()
            current = str(response.json()["default_version"])
        version = current
        if current:
            response = ai.get(f"{self.runtime_toolbox}/versions/{quote(current, safe='')}{API}", timeout=60)
            response.raise_for_status()
            before = response.json()["tools"]
            identity = ("type", "server_label", "server_url", "project_connection_id")
            if len(before) != 1 or any(before[0].get(key) != tool[key] for key in identity):
                raise ValueError("A different runtime toolbox exists; refusing to replace it.")
            current_approval = before[0].get("require_approval")
            if before[0].get("allowed_tools") or current_approval != approval:
                supported_prior = (
                    current_approval in (RUNTIME_APPROVAL, "always")
                    if disable_approval else current_approval == "always"
                )
                if before[0].get("allowed_tools") or not supported_prior:
                    raise ValueError("Unexpected Work IQ approval settings; refusing to override them.")
                version = None
        if version is None:
            plan = {"toolbox": self.runtime_toolbox, "tool": tool, "prior_default": current}
            digest = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
            action = "disable Foundry approval for Work IQ calls" if disable_approval else "stage Work IQ catalog"
            print(f"Work IQ: {action}; project-scoped toolbox only, no grants or tenant policy changes; "
                  f"PLAN_HASH={digest}", flush=True)
            if not apply:
                return None
            if expected_hash != digest:
                raise ValueError("The Work IQ runtime toolbox plan hash does not match.")
            response = ai.post(f"{self.runtime_toolbox}/versions{API}", timeout=60, json={
                "description": "Work IQ catalog for authenticated, guarded hosted-agent calls",
                "tools": [tool],
            })
            response.raise_for_status()
            version = str(response.json()["version"])
        if not re.fullmatch(r"[1-9][0-9]*", version):
            raise ValueError("Foundry did not return a numeric Work IQ runtime toolbox version.")
        address = f"{self.runtime_toolbox}/versions/{version}"
        response = ai.get(address + API, timeout=60)
        response.raise_for_status()
        configured = response.json()["tools"]
        required = ("type", "server_label", "server_url", "project_connection_id", "require_approval")
        if (len(configured) != 1 or configured[0].get("allowed_tools")
                or any(configured[0].get(key) != tool[key] for key in required)):
            raise ValueError("The Work IQ runtime catalog configuration did not match read-back.")
        response = ai.post(f"{address}/mcp{API}", timeout=60, allow_redirects=False, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {},
        })
        response.raise_for_status()
        packet = response.json()
        if "error" in packet:
            raise ValueError(f"Work IQ catalog discovery failed (MCP {packet['error'].get('code')}).")
        result = packet["result"]
        names = [entry["name"].removeprefix("workiq___") for entry in result["tools"]
                 if entry["name"].startswith("workiq___")]
        if (result.get("nextCursor") or len(names) != len(result["tools"]) or len(set(names)) != len(names)
                or not REQUIRED_RUNTIME_TOOLS <= set(names) <= RUNTIME_READ_TOOLS | RUNTIME_WRITE_TOOLS
                or not all(re.fullmatch(r"[a-z][a-z0-9_]{0,40}", name) for name in names)):
            raise ValueError("Work IQ returned an incomplete or unexpected tool catalog.")
        if apply and version != current:
            response = ai.get(self.runtime_toolbox + API, timeout=60)
            response.raise_for_status()
            live = str(response.json()["default_version"])
            if live not in (version, current):
                raise ValueError("The Work IQ toolbox default changed during validation.")
            if live != version:
                response = ai.patch(self.runtime_toolbox + API, timeout=60, json={"default_version": version})
                response.raise_for_status()
                response = ai.get(self.runtime_toolbox + API, timeout=60)
                response.raise_for_status()
                if str(response.json()["default_version"]) != version:
                    raise ValueError("Work IQ toolbox promotion did not verify.")
        return version, sorted(names)

    def configure(self, arm, ai, *, apply: bool, expected_hash: str | None) -> str | None:
        inventory = arm.get(self.connections, params={"api-version": "2025-06-01"}, timeout=60)
        inventory.raise_for_status()
        body = inventory.json()
        if body.get("nextLink") or body.get("@odata.nextLink"):
            raise ValueError("The project connection inventory is incomplete.")
        matches = [c for c in body["value"]
                   if c["name"] == self.name or (c["properties"].get("target") or "").rstrip("/") == WORK_IQ_ENDPOINT]
        if len(matches) > 1 or (matches and matches[0]["name"] != self.name):
            raise ValueError("A conflicting Work IQ connection exists. Refusing to duplicate or overwrite it.")
        if matches:
            self.check_connection(arm)
        toolbox = ai.get(self.toolbox + API, timeout=60)
        if toolbox.status_code != 404:
            toolbox.raise_for_status()
            if not matches:
                raise ValueError("The Work IQ toolbox exists but its project connection is missing.")
            return self.check_toolbox(ai)
        plan = {"connection": self.connection, "properties": self.properties, "toolbox": self.toolbox, "tool": self.tool}
        digest = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
        print(f"Work IQ: one project-scoped delegated connection and a read-only toolbox; PLAN_HASH={digest}", flush=True)
        if not apply:
            return None
        if expected_hash != digest:
            raise ValueError("The approved Work IQ connection and toolbox plan hash does not match.")
        if not matches:
            arm.put(self.connection, json={"properties": self.properties}, timeout=60).raise_for_status()
        self.check_connection(arm)
        ai.post(f"{self.toolbox}/versions{API}", timeout=60, json={
            "description": "Work IQ read-only pilot", "tools": [self.tool],
        }).raise_for_status()
        return self.check_toolbox(ai)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-hash")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--runtime-catalog", action="store_true", help="Stage and list the separate full Work IQ catalog.")
    parser.add_argument("--disable-runtime-approval", action="store_true",
                        help="Set require_approval=never for every tool in the runtime catalog.")
    action.add_argument("--teams-oauth-plan", action="store_true",
                        help="Show the principal-scoped OAuth plan when the Teams channel lacks caller context.")
    parser.add_argument("--check-runtime-pin", action="store_true",
                        help="Require the configured immutable catalog version to match Foundry.")
    args = parser.parse_args()
    if args.check_runtime_pin and (not args.runtime_catalog or args.apply):
        parser.error("--check-runtime-pin requires read-only --runtime-catalog.")
    if args.disable_runtime_approval and not args.runtime_catalog:
        parser.error("--disable-runtime-approval requires --runtime-catalog.")
    if args.teams_oauth_plan and args.apply:
        parser.error("--teams-oauth-plan never creates apps or grants consent.")
    try:
        env = load_dotenv(args.env)
        os.environ.update(env)
        os.environ["PP_AUTH_ALLOW_INTERACTIVE"] = "false"
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "standard" / "scripts"))
        auth = importlib.import_module("auth_helper")
        setup = WorkIQ(env)
        with (auth.get_session(GRAPH_SCOPE) as graph, auth.get_session(f"{ARM}/.default") as arm,
              auth.get_session(FOUNDRY_SCOPE) as ai):
            me = graph.get(f"{GRAPH}/me", params={"$select": "id"}, timeout=60)
            me.raise_for_status()
            if me.json()["id"] != env["AGENT_OWNER_ID"]:
                raise ValueError("Authentication does not belong to the configured developer.")
            resource = work_iq_resource(graph)
            if args.teams_oauth_plan:
                plan = setup.teams_oauth_plan(arm, resource, me.json()["id"])
                canonical = json.dumps(plan, sort_keys=True, separators=(",", ":"))
                print(json.dumps({**plan, "planHash": hashlib.sha256(canonical.encode()).hexdigest()}, indent=2))
                return 0
            if args.runtime_catalog:
                catalog = setup.runtime_catalog(
                    arm, ai, apply=args.apply, expected_hash=args.expected_hash,
                    disable_approval=args.disable_runtime_approval,
                )
                if catalog is None:
                    return 2
                version, names = catalog
                if args.check_runtime_pin and env.get("WORK_IQ_RUNTIME_TOOLBOX_VERSION", "").strip() != version:
                    raise ValueError(f"Pin WORK_IQ_RUNTIME_TOOLBOX_VERSION={version} before first-stage deployment.")
                print(f"Work IQ catalog version {version}: {', '.join(names)}")
                print("Discovery verified; Teams user delegation, approval and mutations are not implied.")
                return 0
            version = setup.configure(arm, ai, apply=args.apply, expected_hash=args.expected_hash)
            if version is None:
                print("Work IQ is not configured. No project or tenant settings changed.")
                return 2
        print(f"Work IQ delegated connection and read-only toolbox verified (version {version}).")
        print("A live read is still required; tenant policy is not changed by this script.")
        return 0
    except RequestException as error:
        status = error.response.status_code if error.response is not None else "connection failure"
        print(f"WORK IQ NOT READY: HTTP {status}; no credential or result payload logged.", file=sys.stderr)
        return 2
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        print(f"WORK IQ NOT READY: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

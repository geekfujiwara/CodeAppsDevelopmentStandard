#!/usr/bin/env python3
"""Provision or verify the OAuth-only, one-shot Logic App for an approved meeting."""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from requests import RequestException
from requests.exceptions import JSONDecodeError

if not Path(__file__).with_name("provision_schedule_trigger.py").is_file():
    from run_first_stage import skill_root

    try:
        sys.path.insert(0, str(skill_root(Path(__file__).resolve().parents[1]) / "scripts"))
    except ValueError as error:
        raise SystemExit(str(error)) from None

from provision_schedule_trigger import ARM, ARM_SCOPE, auth_helper, load_env, need, project_scope, workflow_path

TRIGGER = "On_approved_meeting"
OWNER = "foundry-autopilot-meeting-deadline"
AUDIENCE = "https://ai.azure.com"
CALLBACK_API_VERSIONS = {"2016-06-01", "2016-10-01"}


def workflow_name() -> str:
    return os.getenv("MEETING_DEADLINE_LOGIC_APP") or f"{need('AGENT_NAME')}-meeting-deadline"


def workflow_body(principal: str, *, location: str) -> dict:
    tenant = str(UUID(need("AZURE_TENANT_ID")))
    principal = str(UUID(principal))
    project = need("FOUNDRY_PROJECT_ENDPOINT").rstrip("/")
    agent = need("AGENT_NAME")
    endpoint = f"{project}/agents/{agent}/endpoint/protocols/invocations?api-version=v1&agent_session_id=meeting-wake-"
    secure = {"secureData": {"properties": ["inputs", "outputs"]}}
    policies = {
        f"ManagedIdentity{version}": {"type": "AAD", "claims": [
            {"name": "iss", "value": issuer},
            {"name": "aud", "value": AUDIENCE},
            {"name": "oid", "value": principal},
        ]}
        for version, issuer in (
            (1, f"https://sts.windows.net/{tenant}/"),
            (2, f"https://login.microsoftonline.com/{tenant}/v2.0"),
        )
    }
    return {
        "location": location,
        "identity": {"type": "SystemAssigned"},
        "tags": {"managed-by": OWNER},
        "properties": {
            "state": "Enabled",
            "accessControl": {"triggers": {
                "sasAuthenticationPolicy": {"state": "Disabled"},
                "openAuthenticationPolicies": {"policies": policies},
            }},
            "definition": {
                "$schema": "https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#",
                "contentVersion": "1.0.0.0",
                "triggers": {TRIGGER: {
                    "type": "Request", "kind": "Http", "runtimeConfiguration": secure,
                    "inputs": {"method": "POST", "schema": {
                        "type": "object", "required": ["key", "token", "due"], "additionalProperties": False,
                        "properties": {
                            "key": {"type": "string", "minLength": 64, "maxLength": 64},
                            "token": {"type": "string", "minLength": 32, "maxLength": 32},
                            "due": {"type": "string", "format": "date-time"},
                        },
                    }},
                    "operationOptions": "EnableSchemaValidation",
                }},
                "actions": {
                    "Wait_until_due": {"type": "Wait", "runAfter": {}, "inputs": {
                        "until": {"timestamp": "@triggerBody()?['due']"},
                    }},
                    "Dispatch_one_meeting": {
                        "type": "Http", "runAfter": {"Wait_until_due": ["Succeeded"]},
                        "runtimeConfiguration": secure, "operationOptions": "DisableAsyncPattern",
                        "inputs": {
                            "method": "POST", "uri": f"@concat('{endpoint}', workflow().run.name)",
                            "body": {"type": "meeting_wake", "key": "@triggerBody()?['key']",
                                     "token": "@triggerBody()?['token']"},
                            "retryPolicy": {"type": "none"},
                            "authentication": {"type": "ManagedServiceIdentity", "audience": AUDIENCE},
                        },
                    },
                },
            },
        },
    }


def confirm_workflow(actual: dict, expected: dict) -> None:
    props, wanted = actual.get("properties") or {}, expected["properties"]
    definition, intended = props.get("definition") or {}, wanted["definition"]
    if (actual.get("tags", {}).get("managed-by") != OWNER
            or actual.get("identity", {}).get("type") != "SystemAssigned"
            or not actual["identity"].get("principalId") or props.get("state") != "Enabled"
            or (props.get("accessControl") or {}).get("triggers") != wanted["accessControl"]["triggers"]
            or definition.get("triggers") != intended["triggers"]
            or definition.get("actions") != intended["actions"]):
        raise ValueError("The live Logic App does not match the OAuth-only, one-shot deadline configuration.")


def callback_url(payload: dict) -> str:
    callback = urlsplit(payload["basePath"])
    queries = payload.get("queries") or {}
    api_version = queries.get("api-version")
    if (callback.scheme != "https"
            or not re.fullmatch(r"[a-z0-9.-]+\.logic\.azure\.com(?::443)?", callback.netloc)
            or not re.fullmatch(rf"/workflows/[0-9a-f]{{32}}/triggers/{TRIGGER}/paths/invoke/?", callback.path)
            or callback.query or callback.fragment or queries.keys() != {"api-version"}
            or api_version not in CALLBACK_API_VERSIONS):
        raise ValueError("Logic Apps returned an unexpected callback endpoint.")
    return f"{callback.geturl()}?api-version={api_version}"


def require_invoker_role(arm, principal: str) -> None:
    path = f"{ARM}{project_scope()}/providers/Microsoft.Authorization/roleAssignments"
    result = arm.get(path, params={"api-version": "2022-04-01", "$filter": f"principalId eq '{principal}'"}, timeout=60)
    result.raise_for_status()
    scope = project_scope().casefold()
    for grant in result.json().get("value", []):
        props = grant["properties"]
        if props["scope"].casefold() == scope and props["principalId"].casefold() == principal.casefold():
            role = arm.get(f"{ARM}{props['roleDefinitionId']}?api-version=2022-04-01", timeout=60)
            role.raise_for_status()
            if role.json()["properties"]["roleName"] in {"Foundry Agent Consumer", "Azure AI Agent Consumer"}:
                return
    raise ValueError("The one-shot Logic App needs Foundry Agent Consumer on the target project.")


def read_workflow(arm, principal: str) -> tuple[dict, str]:
    path = f"{ARM}{workflow_path(workflow_name())}"
    result = arm.get(path, timeout=60)
    result.raise_for_status()
    actual = result.json()
    confirm_workflow(actual, workflow_body(principal, location=actual["location"]))
    trigger_path = f"{path.split('?')[0]}/triggers/{TRIGGER}/listCallbackUrl?api-version=2016-06-01"
    response = arm.post(trigger_path, timeout=60)
    response.raise_for_status()
    return actual, callback_url(response.json())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--agent-principal", required=True, help="Verified hosted agent instance principal (object ID).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--execute", action="store_true", help="Create only the dedicated workflow; does not grant RBAC.")
    args = parser.parse_args()
    load_env(args.env)
    try:
        principal = str(UUID(args.agent_principal))
        if not (args.check or args.execute):
            print("Plan only: one OAuth Request, one Delay Until, one managed-identity callback; no recurrence.")
            return 0
        url = f"{ARM}{workflow_path(workflow_name())}"
        with auth_helper.get_session(ARM_SCOPE) as arm:
            if args.execute:
                existing = arm.get(url, timeout=60)
                if existing.status_code == 404:
                    group = f"/subscriptions/{need('AZURE_SUBSCRIPTION_ID')}/resourceGroups/{need('AZURE_RESOURCE_GROUP')}"
                    group_response = arm.get(f"{ARM}{group}?api-version=2021-04-01", timeout=60)
                    group_response.raise_for_status()
                    location = group_response.json()["location"]
                    body = workflow_body(principal, location=location)
                    validation = arm.post(
                        f"{ARM}{group}/providers/Microsoft.Logic/locations/{location}/workflows/"
                        f"{workflow_name()}/validate?api-version=2019-05-01", json=body, timeout=60,
                    )
                    validation.raise_for_status()
                    created = arm.put(url, json=body, timeout=120)
                    created.raise_for_status()
                else:
                    existing.raise_for_status()
            actual, endpoint = read_workflow(arm, principal)
            if args.check:
                require_invoker_role(arm, actual["identity"]["principalId"])
            print(f"One-shot workflow verified (no recurrence); MEETING_DEADLINE_URL={endpoint}")
    except RequestException as error:
        response = error.response
        status = response.status_code if response is not None else "connection failure"
        code = ""
        if response is not None and response.headers.get("Content-Type", "").startswith("application/json"):
            try:
                body = response.json()
            except JSONDecodeError:
                body = None
            details = body.get("error") if isinstance(body, dict) else None
            if isinstance(details, dict):
                candidate = details.get("code")
                if isinstance(candidate, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", candidate):
                    code = f" ({candidate})"
        print(f"One-shot deadline configuration could not be verified: {status}{code}", file=sys.stderr)
        return 2
    except (ValueError, KeyError) as error:
        print(f"One-shot deadline configuration could not be verified: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

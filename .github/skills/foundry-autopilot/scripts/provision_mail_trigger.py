#!/usr/bin/env python3
"""Provision a Logic Apps Outlook trigger for a Foundry hosted agent."""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib
import json
import os
import sys
import time
import uuid
from pathlib import Path

import requests

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[2] / "standard" / "scripts"),
)


ARM = "https://management.azure.com"
ARM_SCOPE = f"{ARM}/.default"
FOUNDRY_SCOPE = "https://ai.azure.com/.default"
INVOKER_ROLES = (
    "Foundry Agent Consumer",
    "Azure AI Agent Consumer",
    "Foundry User",
)
MAIL_INVOCATION_CONTRACT = "trade-mail-v1"
MAIL_INVOCATION_TYPES = (
    "trade_mail_event",
    "trade_mail_delivery",
)
PRODUCTION_SESSION_ID = "logic-app-mail-trigger"


def authentication():
    return importlib.import_module("auth_helper")


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(
            key.strip(), value.strip().strip('"').strip("'")
        )


def need(name: str) -> str:
    value = (os.environ.get(name) or "").strip()
    if not value:
        raise RuntimeError(f"{name} is required.")
    return value


def arm(
    method: str,
    path: str,
    body: dict | None = None,
    *,
    extra_headers: dict[str, str] | None = None,
) -> requests.Response:
    token = authentication().get_token(ARM_SCOPE)
    headers = {"Authorization": f"Bearer {token}"}
    if extra_headers:
        headers.update(extra_headers)
    return requests.request(
        method,
        f"{ARM}{path}",
        headers=headers,
        json=body,
        timeout=120,
    )


def resource_group_path() -> str:
    return (
        f"/subscriptions/{need('AZURE_SUBSCRIPTION_ID')}"
        f"/resourceGroups/{need('AZURE_RESOURCE_GROUP')}"
    )


def agent_url(session_id: str = PRODUCTION_SESSION_ID) -> str:
    return (
        f"{need('FOUNDRY_PROJECT_ENDPOINT').rstrip('/')}"
        f"/agents/{need('AGENT_NAME')}/endpoint/protocols/invocations"
        f"?api-version=v1&agent_session_id={session_id}"
    )


def hosted_agent_queue_expression(action_name: str) -> str:
    body = f"body('{action_name}')"
    return (
        f"@if(contains({body}, '$content'), "
        f"json(base64ToString({body}?['$content']))?['queued'], "
        f"{body}?['queued'])"
    )


def require_mail_trigger_contract(definition: dict) -> None:
    workflow = (definition.get("properties") or {}).get("definition") or {}
    triggers = workflow.get("triggers") or {}
    actions = workflow.get("actions") or {}
    outlook = triggers.get("When_shared_mailbox_email_arrives") or {}
    queries = (outlook.get("inputs") or {}).get("queries") or {}
    if "hasAttachments" in queries:
        raise RuntimeError(
            "The Outlook trigger must not exclude attachments with "
            "hasAttachments=false."
        )
    queued = actions.get("For_each_queued_mail") or {}
    if queued.get("foreach") != hosted_agent_queue_expression(
        "Invoke_hosted_agent"
    ):
        raise RuntimeError(
            "The Hosted Agent queue response must support both direct JSON "
            "and base64 $content wrappers."
        )
    delivery = (
        (queued.get("actions") or {}).get("Process_when_safe") or {}
    ).get("actions") or {}
    send = delivery.get("Send_shared_mail") or {}
    if (
        (send.get("inputs") or {}).get("retryPolicy") or {}
    ).get("type") != "none":
        raise RuntimeError(
            "Shared-mailbox sends must disable connector retries because "
            "delivery may already have succeeded on timeout."
        )


def callback_action(endpoint: str, outcome: str, detail: str) -> dict:
    return {
        "type": "Http",
        "inputs": {
            "method": "POST",
            "uri": endpoint,
            "headers": {"Content-Type": "application/json"},
            "body": {
                "type": "trade_mail_delivery",
                "delivery": {
                    "operation_key": (
                        "@items('For_each_queued_mail')?['operationKey']"
                    ),
                    "outcome": outcome,
                    "detail": detail,
                },
            },
            "authentication": {
                "type": "ManagedServiceIdentity",
                "audience": "https://ai.azure.com",
            },
        },
    }


def workflow_definition(
    *,
    location: str,
    connection_id: str,
    mailbox: str,
    folder_id: str,
    reply_to: str,
) -> dict:
    endpoint = agent_url()
    connection_name = connection_id.rstrip("/").rsplit("/", 1)[-1]
    managed_api = (
        f"/subscriptions/{need('AZURE_SUBSCRIPTION_ID')}/providers/"
        f"Microsoft.Web/locations/{location}/managedApis/office365"
    )
    host = {
        "connection": {
            "name": "@parameters('$connections')['office365']['connectionId']"
        }
    }
    item = "items('For_each_queued_mail')"
    delivery = {
        "Claim_exact_operation": callback_action(
            endpoint,
            "started",
            "Logic Apps claimed this exact operation before send.",
        ),
        "Send_shared_mail": {
            "type": "ApiConnection",
            "runAfter": {
                "Claim_exact_operation": ["Succeeded"],
            },
            "inputs": {
                "host": host,
                "method": "post",
                "path": "/v2/SharedMailbox/Mail",
                "body": {
                    "MailboxAddress": mailbox,
                    "To": f"@{item}?['recipient']",
                    "Subject": f"@{item}?['subject']",
                    "Body": (
                        "@concat('<p>', replace("
                        f"{item}?['body'], "
                        "decodeUriComponent('%0A'), '<br/>'), '</p>')"
                    ),
                    "ReplyTo": reply_to,
                    "Importance": "Normal",
                },
                "retryPolicy": {"type": "none"},
            },
        },
        "Complete_delivery": callback_action(
            endpoint,
            "accepted",
            "Office 365 shared-mailbox connector returned success.",
        ),
        "Mark_claim_unknown": {
            "type": "SetVariable",
            "runAfter": {
                "Claim_exact_operation": ["Failed", "TimedOut"],
            },
            "inputs": {
                "name": "mail_outcome_unknown",
                "value": True,
            },
        },
        "Terminate_claim_unknown": {
            "type": "Terminate",
            "runAfter": {
                "Mark_claim_unknown": ["Succeeded"],
            },
            "inputs": {
                "runStatus": "Failed",
                "runError": {
                    "code": "TradeMailClaimUnknown",
                    "message": (
                        "Exact outbound claim failed; outcome is unknown "
                        "and no later operation may run."
                    ),
                },
            },
        },
        "Record_unknown_delivery": callback_action(
            endpoint,
            "failed",
            "Connector failure or timeout. Outcome unknown; do not retry.",
        ),
        "Mark_delivery_unknown": {
            "type": "SetVariable",
            "runAfter": {
                "Send_shared_mail": ["Failed", "TimedOut"],
            },
            "inputs": {
                "name": "mail_outcome_unknown",
                "value": True,
            },
        },
    }
    delivery["Complete_delivery"]["runAfter"] = {
        "Send_shared_mail": ["Succeeded"]
    }
    delivery["Record_unknown_delivery"]["runAfter"] = {
        "Send_shared_mail": ["Failed", "TimedOut"]
    }
    return {
        "location": location,
        "identity": {"type": "SystemAssigned"},
        "properties": {
            "state": "Disabled",
            "definition": {
                "$schema": (
                    "https://schema.management.azure.com/providers/"
                    "Microsoft.Logic/schemas/"
                    "2016-06-01/workflowdefinition.json#"
                ),
                "contentVersion": "1.0.0.0",
                "parameters": {
                    "$connections": {
                        "defaultValue": {},
                        "type": "Object",
                    },
                },
                "triggers": {
                    "When_shared_mailbox_email_arrives": {
                        "type": "ApiConnection",
                        "inputs": {
                            "host": host,
                            "method": "get",
                            "path": "/v2/SharedMailbox/Mail/OnNewEmail",
                            "queries": {
                                "mailboxAddress": mailbox,
                                "folderId": folder_id,
                                "importance": "Any",
                                "includeAttachments": True,
                            },
                        },
                        "recurrence": {
                            "frequency": "Minute",
                            "interval": 3,
                        },
                        "splitOn": "@triggerBody()?['value']",
                    },
                },
                "actions": {
                    "Initialize_mail_safety": {
                        "type": "InitializeVariable",
                        "runAfter": {},
                        "inputs": {
                            "variables": [
                                {
                                    "name": "mail_outcome_unknown",
                                    "type": "boolean",
                                    "value": False,
                                },
                            ],
                        },
                    },
                    "Invoke_hosted_agent": {
                        "type": "Http",
                        "runAfter": {
                            "Initialize_mail_safety": ["Succeeded"],
                        },
                        "inputs": {
                            "method": "POST",
                            "uri": endpoint,
                            "headers": {
                                "Content-Type": "application/json",
                            },
                            "body": {
                                "type": "trade_mail_event",
                                "mail": "@triggerBody()",
                            },
                            "authentication": {
                                "type": "ManagedServiceIdentity",
                                "audience": "https://ai.azure.com",
                            },
                        },
                    },
                    "For_each_queued_mail": {
                        "type": "Foreach",
                        "runAfter": {
                            "Invoke_hosted_agent": ["Succeeded"],
                        },
                        "foreach": (
                            hosted_agent_queue_expression(
                                "Invoke_hosted_agent"
                            )
                        ),
                        "runtimeConfiguration": {
                            "concurrency": {"repetitions": 1},
                        },
                        "actions": {
                            "Process_when_safe": {
                                "type": "If",
                                "expression": {
                                    "and": [
                                        {
                                            "equals": [
                                                (
                                                    "@variables("
                                                    "'mail_outcome_unknown')"
                                                ),
                                                False,
                                            ],
                                        },
                                    ],
                                },
                                "actions": delivery,
                                "else": {"actions": {}},
                            },
                        },
                    },
                },
                "outputs": {},
            },
            "parameters": {
                "$connections": {
                    "value": {
                        "office365": {
                            "connectionId": connection_id,
                            "connectionName": connection_name,
                            "id": managed_api,
                        },
                    },
                },
            },
        },
    }


def canonical_plan(value: dict) -> tuple[str, str]:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return encoded, hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def deployment_plan(name: str, definition: dict) -> dict:
    """Return the complete cloud target covered by the approval hash."""
    require_mail_trigger_contract(definition)
    return {
        "contract": MAIL_INVOCATION_CONTRACT,
        "invocationTypes": list(MAIL_INVOCATION_TYPES),
        "desiredState": "Enabled",
        "authorization": {
            "allowedRoles": list(INVOKER_ROLES),
            "scope": project_scope(),
        },
        "resourceProviders": ["Microsoft.Logic"],
        "target": {
            "subscriptionId": need("AZURE_SUBSCRIPTION_ID"),
            "resourceGroup": need("AZURE_RESOURCE_GROUP"),
            "name": name,
            "location": need("AZURE_LOCATION"),
            "foundryProjectScope": project_scope(),
            "agentEndpoint": agent_url(),
            "agentSessionId": PRODUCTION_SESSION_ID,
            "outlookConnectionId": need("MAIL_TRIGGER_CONNECTION_ID"),
        },
        "definition": definition,
    }


def require_connected(connection_id: str) -> None:
    response = arm("GET", f"{connection_id}?api-version=2016-06-01")
    response.raise_for_status()
    statuses = response.json().get("properties", {}).get("statuses") or []
    if not any(
        str(row.get("status") or "").casefold() == "connected"
        for row in statuses
    ):
        raise RuntimeError(
            "Office 365 Outlook connection is not Connected."
        )


def project_scope() -> str:
    return (
        f"{resource_group_path()}/providers/Microsoft.CognitiveServices/"
        f"accounts/{need('AZURE_AI_ACCOUNT')}/projects/"
        f"{need('AZURE_AI_PROJECT')}"
    )


def ensure_logic_provider() -> None:
    path = (
        f"/subscriptions/{need('AZURE_SUBSCRIPTION_ID')}"
        "/providers/Microsoft.Logic"
    )
    current = arm("GET", f"{path}?api-version=2021-04-01")
    current.raise_for_status()
    if current.json().get("registrationState") == "Registered":
        return
    registered = arm("POST", f"{path}/register?api-version=2021-04-01")
    registered.raise_for_status()
    for _ in range(30):
        response = arm("GET", f"{path}?api-version=2021-04-01")
        response.raise_for_status()
        if response.json().get("registrationState") == "Registered":
            return
        time.sleep(10)
    raise RuntimeError(
        "Microsoft.Logic resource provider registration did not complete."
    )


def foundry_token() -> str:
    return authentication().get_token(FOUNDRY_SCOPE)


def require_agent_contract() -> None:
    token = foundry_token()
    probe_session = f"mail-capability-probe-{uuid.uuid4()}"
    try:
        response = requests.post(
            agent_url(probe_session),
            headers={"Authorization": f"Bearer {token}"},
            json={"type": "trade_mail_capabilities"},
            timeout=60,
        )
    finally:
        stop = requests.post(
            (
                f"{need('FOUNDRY_PROJECT_ENDPOINT').rstrip('/')}"
                f"/agents/{need('AGENT_NAME')}/endpoint/sessions/"
                f"{probe_session}:stop?api-version=v1"
            ),
            headers={"Authorization": f"Bearer {token}"},
            timeout=60,
        )
        if not stop.ok and stop.status_code != 404:
            raise RuntimeError(
                f"Could not stop capability probe session: {stop.status_code} "
                f"{stop.text[:600]}"
            )
    if not response.ok:
        raise RuntimeError(
            "Agent mail invocation preflight failed: "
            f"{response.status_code} {response.text[:1200]}"
        )
    payload = response.json()
    implemented = set(payload.get("types") or [])
    if (
        payload.get("contract") != MAIL_INVOCATION_CONTRACT
        or payload.get("implemented") is not True
        or not set(MAIL_INVOCATION_TYPES).issubset(implemented)
    ):
        raise RuntimeError(
            "The target agent does not implement the approved mail invocation "
            f"contract: {json.dumps(payload, ensure_ascii=False)}"
        )


def clear_production_session() -> None:
    response = requests.delete(
        (
            f"{need('FOUNDRY_PROJECT_ENDPOINT').rstrip('/')}"
            f"/agents/{need('AGENT_NAME')}/endpoint/sessions/"
            f"{PRODUCTION_SESSION_ID}?api-version=v1"
        ),
        headers={"Authorization": f"Bearer {foundry_token()}"},
        timeout=60,
    )
    if not response.ok and response.status_code != 404:
        raise RuntimeError(
            "Could not clear the production mail session: "
            f"{response.status_code} {response.text[:600]}"
        )


def wait_for_workflow_drain(name: str) -> None:
    first_page = (
        f"{resource_group_path()}/providers/Microsoft.Logic/workflows/"
        f"{name}/runs?api-version=2016-06-01&$top=50"
    )
    for _ in range(30):
        path = first_page
        active: list[dict] = []
        while path:
            response = arm("GET", path)
            response.raise_for_status()
            payload = response.json()
            active.extend(
                row
                for row in payload.get("value") or []
                if str(
                    (row.get("properties") or {}).get("status") or ""
                ).casefold()
                in {"running", "waiting", "paused"}
            )
            next_link = str(payload.get("nextLink") or "")
            if not next_link:
                path = ""
            elif next_link.startswith(ARM):
                path = next_link[len(ARM):]
            else:
                path = next_link
        if not active:
            return
        time.sleep(10)
    raise RuntimeError(
        "Logic App has active runs after Disable; do not clear the mail session."
    )


def grant_invoker_role(principal_id: str) -> dict[str, str]:
    scope = project_scope()
    role = None
    for role_name in INVOKER_ROLES:
        response = arm(
            "GET",
            f"{scope}/providers/Microsoft.Authorization/roleDefinitions"
            f"?api-version=2022-04-01&$filter=roleName eq '{role_name}'",
        )
        rows = response.json().get("value") or []
        if rows:
            role = rows[0]
            break
    if role is None:
        raise RuntimeError("No Foundry invoker role is available.")
    body = {
        "properties": {
            "roleDefinitionId": role["id"],
            "principalId": principal_id,
            "principalType": "ServicePrincipal",
        },
    }
    assignment_name = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{scope}|{role['id']}|{principal_id}",
        )
    )
    assignment_path = (
        f"{scope}/providers/Microsoft.Authorization/roleAssignments/"
        f"{assignment_name}?api-version=2022-04-01"
    )

    def assignment_record(role_definition_id: str, path: str) -> dict[str, str]:
        return {
            "assignmentPath": path,
            "scope": scope,
            "roleName": role_name,
            "roleDefinitionId": role_definition_id,
            "principalId": principal_id,
        }

    def resolve_existing_assignment() -> dict[str, str]:
        listed = arm(
            "GET",
            f"{scope}/providers/Microsoft.Authorization/roleAssignments"
            f"?api-version=2022-04-01&$filter=principalId eq '{principal_id}'",
        )
        if not listed.ok:
            raise RuntimeError(
                f"Existing role assignment lookup failed: "
                f"{listed.status_code} {listed.text[:600]}"
            )
        for row in listed.json().get("value") or []:
            properties = row.get("properties") or {}
            resource_id = str(row.get("id") or "")
            if (
                resource_id.casefold().startswith(f"{scope}/".casefold())
                and str(properties.get("principalId") or "").casefold()
                == principal_id.casefold()
                and str(properties.get("roleDefinitionId") or "").casefold()
                == role["id"].casefold()
            ):
                return assignment_record(
                    role["id"],
                    f"{resource_id}?api-version=2022-04-01",
                )
        raise RuntimeError(
            "RoleAssignmentExists was returned, but no matching assignment "
            "could be read at the approved scope."
        )

    for _ in range(12):
        response = arm(
            "PUT",
            assignment_path,
            body,
        )
        if response.status_code in (200, 201):
            return assignment_record(role["id"], assignment_path)
        if "RoleAssignmentExists" in response.text:
            return resolve_existing_assignment()
        if "PrincipalNotFound" not in response.text:
            raise RuntimeError(
                f"Role assignment failed: {response.status_code} "
                f"{response.text[:600]}"
            )
        time.sleep(10)
    raise RuntimeError("Managed identity did not replicate in time.")


def require_role_readback(assignment: dict[str, str]) -> None:
    for _ in range(12):
        response = arm("GET", assignment["assignmentPath"])
        properties = response.json().get("properties") if response.ok else {}
        if (
            str((properties or {}).get("principalId") or "").casefold()
            == assignment["principalId"].casefold()
            and str((properties or {}).get("roleDefinitionId") or "").casefold()
            == assignment["roleDefinitionId"].casefold()
        ):
            return
        time.sleep(10)
    raise RuntimeError(
        "Foundry invoker role assignment does not match the prepared "
        "principal and role."
    )


def validate_receipt_role(role_definition_id: str, expected_name: str) -> None:
    response = arm(
        "GET",
        f"{role_definition_id}?api-version=2022-04-01",
    )
    if not response.ok:
        raise RuntimeError(
            f"Prepared role definition read-back failed: {response.status_code}"
        )
    role_name = (response.json().get("properties") or {}).get("roleName")
    if role_name != expected_name or expected_name not in INVOKER_ROLES:
        raise RuntimeError("Prepared role assignment is not an approved invoker role.")


def workflow_path(name: str) -> str:
    return (
        f"{resource_group_path()}/providers/Microsoft.Logic/workflows/"
        f"{name}?api-version=2019-05-01"
    )


def require_matching_workflow(
    name: str,
    definition: dict,
    *,
    required_state: str,
) -> dict:
    response = arm("GET", workflow_path(name))
    if not response.ok:
        raise RuntimeError(
            f"Logic App read-back failed: {response.status_code} "
            f"{response.text[:1200]}"
        )
    current = response.json()
    expected = definition
    for field in ("location",):
        if current.get(field) != expected.get(field):
            raise RuntimeError(f"Logic App {field} does not match the approved plan.")
    current_properties = current.get("properties") or {}
    expected_properties = expected.get("properties") or {}
    for field in ("definition", "parameters"):
        if current_properties.get(field) != expected_properties.get(field):
            raise RuntimeError(
                f"Logic App {field} does not match the approved plan."
            )
    if current_properties.get("state") != required_state:
        raise RuntimeError(
            f"Logic App state must be {required_state}, "
            f"not {current_properties.get('state')}."
        )
    if (current.get("identity") or {}).get("type") != "SystemAssigned":
        raise RuntimeError(
            "Logic App is missing the approved system-assigned identity."
        )
    return current


def preparation_receipt(
    *,
    name: str,
    plan_hash: str,
    assignment: dict[str, str],
    workflow_etag: str,
) -> dict:
    return {
        "kind": "logic-app-mail-trigger-preparation-v1",
        "planHash": plan_hash,
        "workflowName": name,
        "workflowResourceId": workflow_path(name).split("?", 1)[0],
        "preparedState": "Disabled",
        "workflowEtag": workflow_etag,
        "agentSessionId": PRODUCTION_SESSION_ID,
        "productionSessionCleared": True,
        "principalId": assignment["principalId"],
        "roleAssignment": assignment,
    }


def require_preparation_receipt(
    path: Path,
    *,
    name: str,
    plan: dict,
    plan_hash: str,
    expected_hash: str | None,
) -> dict:
    if not path.is_file():
        raise RuntimeError(f"Preparation receipt not found: {path}")
    receipt = json.loads(path.read_text(encoding="utf-8"))
    _, receipt_hash = canonical_plan(receipt)
    if expected_hash != receipt_hash:
        raise RuntimeError("Expected preparation receipt hash does not match.")
    if (
        receipt.get("kind") != "logic-app-mail-trigger-preparation-v1"
        or receipt.get("planHash") != plan_hash
        or receipt.get("workflowName") != name
        or receipt.get("workflowResourceId")
        != workflow_path(name).split("?", 1)[0]
        or receipt.get("preparedState") != "Disabled"
        or receipt.get("agentSessionId") != PRODUCTION_SESSION_ID
        or receipt.get("productionSessionCleared") is not True
    ):
        raise RuntimeError("Preparation receipt does not match the approved plan.")
    assignment = receipt.get("roleAssignment") or {}
    if (
        assignment.get("scope") != plan["target"]["foundryProjectScope"]
        or assignment.get("principalId") != receipt.get("principalId")
        or assignment.get("roleName") not in INVOKER_ROLES
    ):
        raise RuntimeError("Preparation receipt authorization target is invalid.")
    validate_receipt_role(
        str(assignment.get("roleDefinitionId") or ""),
        str(assignment.get("roleName") or ""),
    )
    require_role_readback(assignment)
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--expected-hash")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument(
        "--enable",
        action="store_true",
        help="Enable a previously prepared and authorized workflow.",
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--receipt",
        type=Path,
        help="Local preparation receipt written by --execute and read by --enable.",
    )
    parser.add_argument("--expected-receipt-hash")
    args = parser.parse_args()
    if args.execute and args.enable:
        raise RuntimeError("--execute and --enable are separate approval phases.")
    load_env(args.env.resolve())
    connection_id = need("MAIL_TRIGGER_CONNECTION_ID")
    definition = workflow_definition(
        location=need("AZURE_LOCATION"),
        connection_id=connection_id,
        mailbox=need("MAIL_TRIGGER_MAILBOX_ADDRESS"),
        folder_id=(
            os.getenv("MAIL_TRIGGER_FOLDER_ID", "").strip()
            or "Inbox"
        ),
        reply_to=os.getenv(
            "MAIL_TRIGGER_REPLY_TO",
            need("MAIL_TRIGGER_MAILBOX_ADDRESS"),
        ).strip(),
    )
    name = (
        os.getenv("MAIL_TRIGGER_LOGIC_APP_NAME", "").strip()
        or f"{need('AGENT_NAME')}-mail-trigger"
    )
    plan = deployment_plan(name, definition)
    _, plan_hash = canonical_plan(plan)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(
                {
                    "planHash": plan_hash,
                    "cloudWrite": False,
                    **plan,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    print(f"PLAN name={name} hash={plan_hash}")
    if not args.execute and not args.enable:
        return 0
    if args.expected_hash != plan_hash:
        raise RuntimeError("Expected hash does not match the current plan.")
    if args.receipt is None:
        raise RuntimeError(
            "--receipt is required for the prepare/enable approval boundary."
        )
    require_connected(connection_id)
    require_agent_contract()
    ensure_logic_provider()
    if args.enable:
        receipt = require_preparation_receipt(
            args.receipt.resolve(),
            name=name,
            plan=plan,
            plan_hash=plan_hash,
            expected_hash=args.expected_receipt_hash,
        )
        current = require_matching_workflow(
            name,
            definition,
            required_state="Disabled",
        )
        if (
            current.get("etag") != receipt.get("workflowEtag")
            or not current.get("etag")
        ):
            raise RuntimeError(
                "Logic App changed after preparation; create a new receipt."
            )
        principal = (current.get("identity") or {}).get("principalId") or ""
        if (
            not principal
            or str(principal).casefold()
            != str(receipt["principalId"]).casefold()
        ):
            raise RuntimeError(
                "Logic App system-assigned identity changed after preparation."
            )
        wait_for_workflow_drain(name)
        clear_production_session()
        enabled = copy.deepcopy(definition)
        enabled["properties"]["state"] = "Enabled"
        response = arm(
            "PUT",
            workflow_path(name),
            enabled,
            extra_headers={"If-Match": str(current["etag"])},
        )
        if not response.ok:
            raise RuntimeError(
                f"Logic App enable failed: {response.status_code} "
                f"{response.text[:1200]}"
            )
        require_matching_workflow(
            name,
            enabled,
            required_state="Enabled",
        )
        print(
            json.dumps(
                {
                    "status": "enabled",
                    "name": name,
                    "planHash": plan_hash,
                },
                indent=2,
            )
        )
        return 0
    response = arm("PUT", workflow_path(name), definition)
    if not response.ok:
        raise RuntimeError(
            f"Logic App creation failed: {response.status_code} "
            f"{response.text[:1200]}"
        )
    principal = (
        require_matching_workflow(
            name,
            definition,
            required_state="Disabled",
        )
        .get("identity", {})
        .get("principalId")
        or ""
    )
    if not principal:
        raise RuntimeError("Logic App has no system-assigned identity.")
    wait_for_workflow_drain(name)
    clear_production_session()
    assignment = grant_invoker_role(str(principal))
    require_role_readback(assignment)
    prepared = require_matching_workflow(
        name,
        definition,
        required_state="Disabled",
    )
    if (
        str((prepared.get("identity") or {}).get("principalId") or "")
        != str(principal)
        or not prepared.get("etag")
    ):
        raise RuntimeError(
            "Logic App identity or ETag changed while preparing authorization."
        )
    receipt = preparation_receipt(
        name=name,
        plan_hash=plan_hash,
        assignment=assignment,
        workflow_etag=str(prepared["etag"]),
    )
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _, receipt_hash = canonical_plan(receipt)
    print(
        json.dumps(
            {
                "status": "prepared-disabled",
                "name": name,
                "principalId": principal,
                "planHash": plan_hash,
                "receipt": str(args.receipt.resolve()),
                "receiptHash": receipt_hash,
                "next": (
                    "Review the prepared identity and role receipt, then run "
                    "the same command with --enable and "
                    "--expected-receipt-hash."
                ),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

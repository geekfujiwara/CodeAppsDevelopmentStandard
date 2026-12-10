#!/usr/bin/env python3
"""Provision Graph delta/send mail transport for a Foundry hosted agent."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

from provision_mail_trigger import (
    arm,
    ensure_logic_provider,
    grant_invoker_role,
    load_env,
    need,
    resource_group_path,
)

POLL_TYPE = "trade_mail_poll"
GRAPH_PAGE_TYPE = "trade_mail_graph_page"
DELIVERY_TYPE = "trade_mail_delivery"
MAIL_INVOCATION_TYPES = (POLL_TYPE, GRAPH_PAGE_TYPE, DELIVERY_TYPE)


def agent_url(session_id: str = "logic-app-mail-poll") -> str:
    return (
        f"{need('FOUNDRY_PROJECT_ENDPOINT').rstrip('/')}"
        f"/agents/{need('AGENT_NAME')}/endpoint/protocols/invocations"
        f"?api-version=v1&agent_session_id={session_id}"
    )


def decode_action(action_name: str) -> str:
    body = f"body('{action_name}')"
    return (
        f"@if(contains({body}, '$content'), "
        f"json(base64ToString({body}?['$content'])), {body})"
    )


def workflow_definition(location: str, *, enabled: bool = False) -> dict:
    endpoint = agent_url()
    item = "@items('For_each_queued_mail')"
    graph_send = {
        "Send_agent_graph_mail": {
            "type": "Http",
            "runAfter": {},
            "inputs": {
                "method": "POST",
                "uri": (
                    "https://graph.microsoft.com/v1.0/users/"
                    f"{need('MAIL_POLL_AGENT_MAILBOX_OBJECT_ID')}/sendMail"
                ),
                "headers": {"Content-Type": "application/json"},
                "body": {
                    "message": {
                        "subject": f"{item}?['subject']",
                        "body": {
                            "contentType": "Text",
                            "content": f"{item}?['body']",
                        },
                        "toRecipients": [
                            {
                                "emailAddress": {
                                    "address": f"{item}?['recipient']"
                                }
                            }
                        ],
                        "replyTo": [
                            {
                                "emailAddress": {
                                    "address": need("MAIL_POLL_REPLY_TO")
                                }
                            }
                        ],
                        "attachments": f"{item}?['attachments']",
                    },
                    "saveToSentItems": True,
                },
                "authentication": {
                    "type": "ManagedServiceIdentity",
                    "audience": "https://graph.microsoft.com",
                },
                "retryPolicy": {"type": "none"},
            },
        },
        "Complete_delivery": {
            "type": "Http",
            "runAfter": {"Send_agent_graph_mail": ["Succeeded"]},
            "inputs": {
                "method": "POST",
                "uri": endpoint,
                "headers": {"Content-Type": "application/json"},
                "body": {
                    "type": DELIVERY_TYPE,
                    "delivery": {
                        "operation_key": f"{item}?['operationKey']",
                        "outcome": "accepted",
                        "sender": need("MAIL_POLL_AGENT_MAILBOX_UPN"),
                        "transport": "logic-app-graph",
                        "status_code": 202,
                        "detail": "Graph sendMail returned 202.",
                    },
                },
                "authentication": {
                    "type": "ManagedServiceIdentity",
                    "audience": "https://ai.azure.com",
                },
                "retryPolicy": {"type": "none"},
            },
        },
        "Record_unknown_delivery": {
            "type": "Http",
            "runAfter": {
                "Send_agent_graph_mail": ["Failed", "TimedOut"]
            },
            "inputs": {
                "method": "POST",
                "uri": endpoint,
                "headers": {"Content-Type": "application/json"},
                "body": {
                    "type": DELIVERY_TYPE,
                    "delivery": {
                        "operation_key": f"{item}?['operationKey']",
                        "outcome": "failed",
                        "sender": need("MAIL_POLL_AGENT_MAILBOX_UPN"),
                        "transport": "logic-app-graph",
                        "detail": "Graph send outcome is unknown; do not retry.",
                    },
                },
                "authentication": {
                    "type": "ManagedServiceIdentity",
                    "audience": "https://ai.azure.com",
                },
                "retryPolicy": {"type": "none"},
            },
        },
        "Stop_later_deliveries": {
            "type": "SetVariable",
            "runAfter": {
                "Send_agent_graph_mail": ["Failed", "TimedOut"]
            },
            "inputs": {
                "name": "mail_outcome_unknown",
                "value": True,
            },
        },
    }
    return {
        "location": location,
        "identity": {"type": "SystemAssigned"},
        "properties": {
            "state": "Enabled" if enabled else "Disabled",
            "definition": {
                "$schema": (
                    "https://schema.management.azure.com/providers/"
                    "Microsoft.Logic/schemas/"
                    "2016-06-01/workflowdefinition.json#"
                ),
                "contentVersion": "1.0.0.0",
                "parameters": {},
                "triggers": {
                    "Every_minute": {
                        "type": "Recurrence",
                        "recurrence": {
                            "frequency": "Minute",
                            "interval": 1,
                        },
                        "runtimeConfiguration": {
                            "concurrency": {"runs": 1}
                        },
                    }
                },
                "actions": {
                    "Get_poll_plan": {
                        "type": "Http",
                        "runAfter": {},
                        "inputs": {
                            "method": "POST",
                            "uri": endpoint,
                            "headers": {"Content-Type": "application/json"},
                            "body": {
                                "type": POLL_TYPE,
                                "maxMessages": 5,
                            },
                            "authentication": {
                                "type": "ManagedServiceIdentity",
                                "audience": "https://ai.azure.com",
                            },
                            "retryPolicy": {"type": "none"},
                        },
                    },
                    "Decode_poll_plan": {
                        "type": "Compose",
                        "runAfter": {"Get_poll_plan": ["Succeeded"]},
                        "inputs": decode_action("Get_poll_plan"),
                    },
                    "Get_graph_delta_page": {
                        "type": "Http",
                        "runAfter": {
                            "Decode_poll_plan": ["Succeeded"]
                        },
                        "inputs": {
                            "method": "GET",
                            "uri": (
                                "@outputs('Decode_poll_plan')?['graphUrl']"
                            ),
                            "authentication": {
                                "type": "ManagedServiceIdentity",
                                "audience": "https://graph.microsoft.com",
                            },
                            "retryPolicy": {"type": "none"},
                        },
                    },
                    "Process_graph_delta_page": {
                        "type": "Http",
                        "runAfter": {
                            "Get_graph_delta_page": ["Succeeded"]
                        },
                        "inputs": {
                            "method": "POST",
                            "uri": endpoint,
                            "headers": {"Content-Type": "application/json"},
                            "body": {
                                "type": GRAPH_PAGE_TYPE,
                                "poll": "@outputs('Decode_poll_plan')",
                                "page": "@body('Get_graph_delta_page')",
                            },
                            "authentication": {
                                "type": "ManagedServiceIdentity",
                                "audience": "https://ai.azure.com",
                            },
                            "retryPolicy": {"type": "none"},
                        },
                    },
                    "Decode_processed_page": {
                        "type": "Compose",
                        "runAfter": {
                            "Process_graph_delta_page": ["Succeeded"]
                        },
                        "inputs": decode_action(
                            "Process_graph_delta_page"
                        ),
                    },
                    "Initialize_delivery_safety": {
                        "type": "InitializeVariable",
                        "runAfter": {
                            "Decode_processed_page": ["Succeeded"]
                        },
                        "inputs": {
                            "variables": [
                                {
                                    "name": "mail_outcome_unknown",
                                    "type": "boolean",
                                    "value": False,
                                }
                            ]
                        },
                    },
                    "For_each_queued_mail": {
                        "type": "Foreach",
                        "runAfter": {
                            "Initialize_delivery_safety": ["Succeeded"]
                        },
                        "foreach": (
                            "@outputs('Decode_processed_page')?['queued']"
                        ),
                        "runtimeConfiguration": {
                            "concurrency": {"repetitions": 1}
                        },
                        "actions": {
                            "Claim_exact_operation": {
                                "type": "Http",
                                "runAfter": {},
                                "inputs": {
                                    "method": "POST",
                                    "uri": endpoint,
                                    "headers": {
                                        "Content-Type": "application/json"
                                    },
                                    "body": {
                                        "type": DELIVERY_TYPE,
                                        "delivery": {
                                            "operation_key": (
                                                f"{item}?['operationKey']"
                                            ),
                                            "outcome": "started",
                                            "sender": need(
                                                "MAIL_POLL_AGENT_MAILBOX_UPN"
                                            ),
                                            "transport": (
                                                "logic-app-graph"
                                            ),
                                            "detail": (
                                                "Exact Graph send claimed."
                                            ),
                                        },
                                    },
                                    "authentication": {
                                        "type": (
                                            "ManagedServiceIdentity"
                                        ),
                                        "audience": (
                                            "https://ai.azure.com"
                                        ),
                                    },
                                    "retryPolicy": {"type": "none"},
                                },
                            },
                            "Decode_claim": {
                                "type": "Compose",
                                "runAfter": {
                                    "Claim_exact_operation": [
                                        "Succeeded"
                                    ]
                                },
                                "inputs": decode_action(
                                    "Claim_exact_operation"
                                ),
                            },
                            "Send_when_claimed": {
                                "type": "If",
                                "runAfter": {
                                    "Decode_claim": ["Succeeded"]
                                },
                                "expression": {
                                    "and": [
                                        {
                                            "equals": [
                                                "@outputs('Decode_claim')?['claimed']",
                                                True,
                                            ]
                                        }
                                    ]
                                },
                                "actions": graph_send,
                                "else": {"actions": {}},
                            },
                        },
                    },
                },
                "outputs": {},
            },
            "parameters": {},
        },
    }


def canonical_plan(value: dict) -> tuple[dict, str]:
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return value, hashlib.sha256(canonical.encode()).hexdigest()


def workflow_path(name: str) -> str:
    return (
        f"{resource_group_path()}/providers/Microsoft.Logic/workflows/"
        f"{name}?api-version=2019-05-01"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env",
        type=Path,
        default=Path(".env"),
    )
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--enable", action="store_true")
    parser.add_argument("--expected-hash")
    parser.add_argument("--expected-principal-id")
    parser.add_argument("--confirm-mail-rbac")
    args = parser.parse_args()
    if args.prepare and args.enable:
        parser.error("--prepare and --enable are mutually exclusive")
    load_env(args.env.resolve())
    name = os.getenv("MAIL_POLL_LOGIC_APP_NAME") or (
        f"{need('AGENT_NAME')}-mail-poll"
    )
    disabled = workflow_definition(need("AZURE_LOCATION"))
    _, plan_hash = canonical_plan(disabled)
    if not args.prepare and not args.enable:
        print(
            f"PLAN name={name} hash={plan_hash} "
            "state=Disabled next=Exchange Application RBAC"
        )
        return 0
    if args.expected_hash != plan_hash:
        raise RuntimeError("The approved mail-poll plan hash does not match.")
    ensure_logic_provider()
    path = workflow_path(name)
    if args.prepare:
        response = arm("PUT", path, disabled)
        if not response.ok:
            raise RuntimeError(
                f"Logic App prepare failed: {response.status_code} "
                f"{response.text[:1200]}"
            )
        principal_id = str(
            response.json().get("identity", {}).get("principalId") or ""
        )
        if not principal_id:
            raise RuntimeError("Logic App has no managed identity.")
        assignment = grant_invoker_role(principal_id)
        print(
            json.dumps(
                {
                    "state": "Disabled",
                    "principalId": principal_id,
                    "foundryRoleAssignment": assignment.get(
                        "assignmentPath"
                    ),
                    "mailRbacRequired": [
                        "Application Mail.Read",
                        "Application Mail.Send",
                    ],
                    "mailbox": need("MAIL_POLL_AGENT_MAILBOX_UPN"),
                    "planHash": plan_hash,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.confirm_mail_rbac != "verified":
        raise RuntimeError(
            "Enable requires --confirm-mail-rbac verified after "
            "Test-ServicePrincipalAuthorization read-back."
        )
    current = arm("GET", path)
    if not current.ok:
        raise RuntimeError(
            f"Logic App read-back failed: {current.status_code}"
        )
    principal_id = str(
        current.json().get("identity", {}).get("principalId") or ""
    )
    if principal_id != args.expected_principal_id:
        raise RuntimeError("Logic App managed identity drifted.")
    current_payload = current.json()
    readback = workflow_definition(need("AZURE_LOCATION"))
    readback["identity"] = {"type": "SystemAssigned"}
    readback["properties"]["definition"] = (
        (current_payload.get("properties") or {}).get("definition") or {}
    )
    readback["properties"]["parameters"] = (
        (current_payload.get("properties") or {}).get("parameters") or {}
    )
    _, readback_hash = canonical_plan(readback)
    if (
        (current_payload.get("properties") or {}).get("state")
        != "Disabled"
        or readback_hash != plan_hash
    ):
        raise RuntimeError("Disabled Logic App definition drifted.")
    enabled = workflow_definition(need("AZURE_LOCATION"), enabled=True)
    response = arm("PUT", path, enabled)
    if not response.ok:
        raise RuntimeError(
            f"Logic App enable failed: {response.status_code} "
            f"{response.text[:1200]}"
        )
    print(
        json.dumps(
            {
                "state": "Enabled",
                "principalId": principal_id,
                "planHash": plan_hash,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

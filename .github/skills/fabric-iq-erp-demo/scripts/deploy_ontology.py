"""Create or update a Fabric Ontology idempotently and verify its full definition."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from deploy_semantic_model import (
    FABRIC_API,
    decode_definition,
    request,
    token,
    verify_definition_content,
    wait_operation,
)


def verify_source_binding(actual: dict, expected: dict, workspace_id: str) -> None:
    actual_parts = decode_definition(actual)
    expected_parts = decode_definition(expected)
    actual_text = "\n".join(actual_parts.values())
    expected_text = "\n".join(expected_parts.values())
    expected_databases = {
        match.group(1)
        for match in re.finditer(r'Sql\.Database\(\s*"[^"]+"\s*,\s*"([^"]+)"\s*\)', expected_text)
    }
    if len(expected_databases) != 1:
        raise RuntimeError(f"ontology definition must target one SQL database, got {sorted(expected_databases)}")
    database = next(iter(expected_databases))
    guid_match = re.search(
        r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$",
        database,
        re.IGNORECASE,
    )
    if not guid_match:
        raise RuntimeError(f"ontology SQL database name does not include an item ID: {database}")
    expected_binding = (
        "ONT_ALM_SQL_DATABASE-SQLDatabase:"
        f"{workspace_id}:{guid_match.group(1).lower()}"
    )
    expected_calls = re.findall(r"Sql\.Database\(", expected_text)
    actual_calls = re.findall(
        r'Sql\.Database\(\s*"([^"]+)"\s*,\s*"([^"]+)"\s*\)',
        actual_text,
    )
    if len(actual_calls) != len(expected_calls):
        raise RuntimeError(
            "ontology source call count is stale: "
            f"expected {len(expected_calls)}, actual {len(actual_calls)}"
        )
    invalid = [
        (endpoint, binding)
        for endpoint, binding in actual_calls
        if endpoint != "ONT_ALM_SQL_ENDPOINT" or binding.lower() != expected_binding.lower()
    ]
    if invalid:
        raise RuntimeError(
            f"ontology source binding is stale or incomplete; expected "
            f"ONT_ALM_SQL_ENDPOINT/{expected_binding}, invalid={invalid}"
        )


def list_ontologies(bearer: str, workspace_id: str) -> list[dict]:
    _, payload, _ = request(
        "GET",
        f"{FABRIC_API}/v1/workspaces/{workspace_id}/items?type=Ontology",
        bearer,
    )
    return payload.get("value", [])


def get_definition(bearer: str, workspace_id: str, ontology_id: str) -> dict:
    status, payload, headers = request(
        "POST",
        f"{FABRIC_API}/v1/workspaces/{workspace_id}/ontologies/{ontology_id}/getDefinition",
        bearer,
        {},
    )
    if status == 202:
        location = headers.get("location")
        if not location:
            raise RuntimeError("getDefinition returned 202 without Location")
        wait_operation(bearer, location)
        result_status, result, _ = request("GET", f"{location}/result", bearer)
        if result_status != 200:
            raise RuntimeError(f"getDefinition result returned {result_status}")
        payload = result
    definition = payload.get("definition", payload)
    if not isinstance(definition, dict):
        raise RuntimeError("ontology getDefinition did not return a definition")
    return definition


def deploy(payload_path: Path, workspace_id: str, *, update_existing: bool = False) -> dict:
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    display_name = str(payload["displayName"])
    bearer = token()
    existing = next(
        (item for item in list_ontologies(bearer, workspace_id) if item.get("displayName") == display_name),
        None,
    )
    created = existing is None
    updated = False
    if existing is None:
        status, _, headers = request(
            "POST",
            f"{FABRIC_API}/v1/workspaces/{workspace_id}/ontologies",
            bearer,
            payload,
        )
        if status == 202:
            location = headers.get("location")
            if not location:
                raise RuntimeError("ontology creation returned 202 without Location")
            wait_operation(bearer, location)
        existing = next(
            (
                item
                for item in list_ontologies(bearer, workspace_id)
                if item.get("displayName") == display_name
            ),
            None,
        )
        if existing is None:
            raise RuntimeError("ontology was not returned by list after successful creation")
    elif update_existing:
        status, _, headers = request(
            "POST",
            f"{FABRIC_API}/v1/workspaces/{workspace_id}/ontologies/{existing['id']}/updateDefinition",
            bearer,
            {"definition": payload["definition"]},
        )
        if status == 202:
            location = headers.get("location")
            if not location:
                raise RuntimeError("ontology update returned 202 without Location")
            wait_operation(bearer, location)
        updated = True
    definition = get_definition(bearer, workspace_id, str(existing["id"]))
    verify_source_binding(definition, payload["definition"], workspace_id)
    parts = verify_definition_content(
        definition,
        payload["definition"],
        normalize_ontology_binding=True,
    )
    return {
        "status": "verified",
        "created": created,
        "updated": updated,
        "workspaceId": workspace_id,
        "id": existing["id"],
        "displayName": display_name,
        "definitionParts": parts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--payload", required=True)
    parser.add_argument("--update", action="store_true", dest="update_existing")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    report = deploy(Path(args.payload), args.workspace_id, update_existing=args.update_existing)
    if args.out:
        output = Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

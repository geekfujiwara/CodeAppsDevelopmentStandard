"""Create or update a Fabric Ontology idempotently and verify its full definition."""

from __future__ import annotations

import argparse
import base64
import copy
import json
import re
from pathlib import Path
from urllib.parse import urlencode

from deploy_semantic_model import (
    FABRIC_API,
    decode_definition,
    request,
    token,
    verify_definition_content,
    wait_operation,
)


ELEMENT_RE = re.compile(
    r"^(?P<indent>\s*)(?P<kind>"
    r"entityRelationship|relationship|entity|property|table|column|expression|namespace"
    r")\s+(?P<name>\S+)"
)
LINEAGE_RE = re.compile(r"^(?P<indent>\s*)lineageTag:\s*(?P<tag>\S+)\s*$")


def _lineage_indexes(lines: list[str]) -> dict[tuple[str, str], tuple[int, str]]:
    indexed = {}
    for index, line in enumerate(lines):
        match = ELEMENT_RE.match(line)
        if not match:
            continue
        element_indent = len(match.group("indent"))
        for child_index in range(index + 1, len(lines)):
            child = lines[child_index]
            if not child.strip():
                continue
            child_indent = len(child) - len(child.lstrip())
            if child_indent <= element_indent:
                break
            lineage = LINEAGE_RE.match(child)
            if lineage:
                indexed[(match.group("kind"), match.group("name"))] = (
                    child_index,
                    lineage.group("tag"),
                )
                break
    return indexed


def preserve_existing_lineage_tags(actual: dict, expected: dict) -> tuple[dict, int]:
    actual_parts = decode_definition(actual)
    merged = copy.deepcopy(expected)
    preserved = 0
    for part in merged.get("parts", []):
        path = str(part.get("path") or "")
        if path not in actual_parts:
            continue
        try:
            expected_text = base64.b64decode(
                part.get("payload", ""),
                validate=True,
            ).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise RuntimeError(f"Expected ontology part is invalid: {path}") from error
        expected_lines = expected_text.replace("\r\n", "\n").splitlines()
        expected_indexes = _lineage_indexes(expected_lines)
        actual_indexes = _lineage_indexes(actual_parts[path].splitlines())
        for element, (line_index, generated_tag) in expected_indexes.items():
            actual = actual_indexes.get(element)
            if actual is None or actual[1] == generated_tag:
                continue
            indentation = expected_lines[line_index][
                : len(expected_lines[line_index]) - len(expected_lines[line_index].lstrip())
            ]
            expected_lines[line_index] = f"{indentation}lineageTag: {actual[1]}"
            preserved += 1
        part["payload"] = base64.b64encode(
            ("\n".join(expected_lines) + "\n").encode("utf-8")
        ).decode("ascii")
    return merged, preserved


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
    base_url = f"{FABRIC_API}/v1/workspaces/{workspace_id}/items?type=Ontology"
    url = base_url
    seen_urls = set()
    items = []
    while url:
        if url in seen_urls:
            raise RuntimeError(f"Fabric Ontology pagination loop detected: {url}")
        seen_urls.add(url)
        _, payload, _ = request("GET", url, bearer)
        page_items = payload.get("value", [])
        if not isinstance(page_items, list):
            raise RuntimeError("Fabric Ontology list did not return a value array")
        items.extend(page_items)
        next_url = payload.get("continuationUri") or payload.get("nextLink")
        continuation_token = payload.get("continuationToken")
        if next_url:
            url = str(next_url)
        elif continuation_token:
            url = f"{base_url}&{urlencode({'continuationToken': continuation_token})}"
        else:
            url = ""
    return items


def select_ontology(
    items: list[dict],
    display_name: str,
    ontology_id: str | None = None,
) -> dict | None:
    if ontology_id:
        matches = [item for item in items if str(item.get("id") or "") == ontology_id]
        if not matches:
            raise RuntimeError(f"Ontology ID was not found: {ontology_id}")
        if len(matches) != 1:
            raise RuntimeError(f"Ontology ID is ambiguous: {ontology_id}")
        if str(matches[0].get("displayName") or "") != display_name:
            raise RuntimeError(
                f"Ontology ID {ontology_id} has display name "
                f"{matches[0].get('displayName')!r}, expected {display_name!r}"
            )
        return matches[0]
    matches = [
        item
        for item in items
        if item.get("displayName") == display_name and item.get("type") == "Ontology"
    ]
    if len(matches) > 1:
        ids = sorted(str(item.get("id")) for item in matches)
        raise RuntimeError(
            f"Ontology display name {display_name!r} is ambiguous; pass --ontology-id. "
            f"Matches: {ids}"
        )
    return matches[0] if matches else None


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


def deploy(
    payload_path: Path,
    workspace_id: str,
    *,
    update_existing: bool = False,
    ontology_id: str | None = None,
) -> dict:
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    display_name = str(payload["displayName"])
    bearer = token()
    existing = select_ontology(
        list_ontologies(bearer, workspace_id),
        display_name,
        ontology_id,
    )
    created = existing is None
    if existing is None and ontology_id:
        raise RuntimeError(f"Cannot create a missing Ontology with explicit ID {ontology_id}")
    updated = False
    expected_definition = payload["definition"]
    preserved_lineage_tags = 0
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
        existing = select_ontology(list_ontologies(bearer, workspace_id), display_name)
        if existing is None:
            raise RuntimeError("ontology was not returned by list after successful creation")
    elif update_existing:
        current_definition = get_definition(bearer, workspace_id, str(existing["id"]))
        expected_definition, preserved_lineage_tags = preserve_existing_lineage_tags(
            current_definition,
            expected_definition,
        )
        status, _, headers = request(
            "POST",
            f"{FABRIC_API}/v1/workspaces/{workspace_id}/ontologies/{existing['id']}/updateDefinition",
            bearer,
            {"definition": expected_definition},
        )
        if status == 202:
            location = headers.get("location")
            if not location:
                raise RuntimeError("ontology update returned 202 without Location")
            wait_operation(bearer, location)
        updated = True
    definition = get_definition(bearer, workspace_id, str(existing["id"]))
    verify_source_binding(definition, expected_definition, workspace_id)
    parts = verify_definition_content(
        definition,
        expected_definition,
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
        "lineageTagsPreserved": preserved_lineage_tags,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--payload", required=True)
    parser.add_argument("--update", action="store_true", dest="update_existing")
    parser.add_argument(
        "--ontology-id",
        help="Explicit Ontology item ID; required when a display name is duplicated",
    )
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    report = deploy(
        Path(args.payload),
        args.workspace_id,
        update_existing=args.update_existing,
        ontology_id=args.ontology_id,
    )
    if args.out:
        output = Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

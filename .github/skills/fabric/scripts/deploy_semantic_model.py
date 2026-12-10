"""Create a Fabric semantic model idempotently from a generated definition."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode


FABRIC_API = "https://api.fabric.microsoft.com"


def token() -> str:
    if os.name == "nt":
        az = shutil.which("az") or shutil.which("az.cmd")
        if not az:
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
            FABRIC_API,
            "--query",
            "accessToken",
            "-o",
            "tsv",
        ]
    completed = subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
    )
    value = completed.stdout.strip()
    if not value:
        raise RuntimeError("Azure CLI returned no Fabric access token")
    return value


def request(method: str, url: str, bearer: str, body: dict | None = None) -> tuple[int, dict, dict[str, str]]:
    encoded = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=encoded,
        method=method,
        headers={
            "Authorization": f"Bearer {bearer}",
            "Accept": "application/json",
            **({"Content-Type": "application/json; charset=utf-8"} if body is not None else {}),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as response:
            raw = response.read()
            payload = json.loads(raw) if raw else {}
            headers = {key.lower(): value for key, value in response.headers.items()}
            return response.status, payload, headers
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"raw": raw}
        raise RuntimeError(f"{method} {url} -> {error.code}: {json.dumps(payload, ensure_ascii=False)[:1200]}") from error


def wait_operation(bearer: str, location: str) -> dict:
    deadline = time.monotonic() + 1800
    while True:
        status, payload, _ = request("GET", location, bearer)
        state = str(payload.get("status") or "").lower()
        if status == 200 and state in {"succeeded", "failed", "cancelled", "canceled"}:
            if state != "succeeded":
                raise RuntimeError(f"Fabric operation {state}: {json.dumps(payload, ensure_ascii=False)}")
            return payload
        if time.monotonic() > deadline:
            raise TimeoutError(f"Fabric operation timed out: {location}")
        time.sleep(20)


def list_models(bearer: str, workspace_id: str) -> list[dict]:
    base_url = f"{FABRIC_API}/v1/workspaces/{workspace_id}/items?type=SemanticModel"
    url = base_url
    seen_urls = set()
    items = []
    while url:
        if url in seen_urls:
            raise RuntimeError(f"Fabric semantic model pagination loop detected: {url}")
        seen_urls.add(url)
        _, payload, _ = request("GET", url, bearer)
        page_items = payload.get("value", [])
        if not isinstance(page_items, list):
            raise RuntimeError("Fabric semantic model list did not return a value array")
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


def select_model(
    items: list[dict],
    display_name: str,
    model_id: str | None = None,
) -> dict | None:
    if model_id:
        matches = [item for item in items if str(item.get("id") or "") == model_id]
        if len(matches) != 1:
            raise RuntimeError(f"Semantic model ID was not found uniquely: {model_id}")
        selected = matches[0]
        if str(selected.get("displayName") or "") != display_name:
            raise RuntimeError(
                f"Semantic model ID {model_id} has display name "
                f"{selected.get('displayName')!r}, expected {display_name!r}"
            )
        if selected.get("type") not in {None, "SemanticModel"}:
            raise RuntimeError(
                f"Semantic model ID {model_id} is not a SemanticModel: {selected.get('type')!r}"
            )
        return selected
    matches = [
        item
        for item in items
        if item.get("displayName") == display_name
        and item.get("type") in {None, "SemanticModel"}
    ]
    if len(matches) > 1:
        ids = sorted(str(item.get("id")) for item in matches)
        raise RuntimeError(
            f"Semantic model display name {display_name!r} is ambiguous; pass --model-id. "
            f"Matches: {ids}"
        )
    return matches[0] if matches else None


def get_definition(bearer: str, workspace_id: str, model_id: str) -> dict:
    status, payload, headers = request(
        "POST",
        f"{FABRIC_API}/v1/workspaces/{workspace_id}/semanticModels/{model_id}/getDefinition?format=TMDL",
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
        raise RuntimeError("semantic model getDefinition did not return a definition")
    return definition


def _canonical_part(payload: str) -> str:
    return payload.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff").rstrip()


def decode_definition(definition: dict) -> dict[str, str]:
    parts = definition.get("parts", [])
    if not isinstance(parts, list) or not parts:
        raise RuntimeError("Fabric definition has no parts")
    decoded: dict[str, str] = {}
    for part in parts:
        part_path = str(part.get("path") or "")
        payload = part.get("payload")
        if not part_path or not isinstance(payload, str):
            raise RuntimeError("Fabric definition part is missing path or payload")
        if part_path in decoded:
            raise RuntimeError(f"Fabric definition has duplicate part: {part_path}")
        try:
            decoded[part_path] = _canonical_part(
                base64.b64decode(payload, validate=True).decode("utf-8")
            )
        except (ValueError, UnicodeDecodeError) as error:
            raise RuntimeError(f"Fabric definition part is not valid UTF-8 base64: {part_path}") from error
    return decoded


def _normalize_tmdl_line(line: str) -> str:
    stripped = line.strip()
    stripped = re.sub(r"^measure\s+'((?:''|[^'])+)'\s*=", r"measure \1 =", stripped)
    synonym = re.fullmatch(r"synonym '((?:''|[^'])+)'", stripped)
    if synonym and not any(character.isspace() for character in synonym.group(1)):
        unquoted_synonym = synonym.group(1).replace("''", "'")
        stripped = f"synonym {unquoted_synonym}"
    return stripped


def _canonical_tmdl(
    content: str,
    *,
    normalize_ontology_binding: bool,
) -> tuple:
    ignored = {"isNullable: true"}
    if normalize_ontology_binding:
        content = re.sub(
            r'Sql\.Database\(\s*"[^"]+"\s*,\s*"[^"]+"\s*\)',
            "Sql.Database(<BOUND_SQL_DATABASE>)",
            content,
        )
        ignored.update(
            {
                "defaultPowerBIDataSourceVersion: powerBI_V3",
                "sourceQueryCulture: en-US",
            }
        )

    root: dict = {"text": "", "indent": -1, "children": []}
    stack: list[tuple[int, dict]] = [(-1, root)]
    for raw_line in content.splitlines():
        text = _normalize_tmdl_line(raw_line)
        if not text or text in ignored:
            continue
        indentation = len(raw_line) - len(raw_line.lstrip(" \t"))
        node = {"text": text, "indent": indentation, "children": []}
        while stack[-1][0] >= indentation:
            stack.pop()
        stack[-1][1]["children"].append(node)
        stack.append((indentation, node))

    def canonical(node: dict, *, preserve: bool = False) -> tuple:
        text = str(node["text"])
        preserve_here = preserve or text == "source =" or text.startswith("expression ")
        children = [canonical(child, preserve=preserve_here) for child in node["children"]]
        if not preserve_here:
            children.sort(key=repr)
        return text, tuple(children)

    return canonical(root)


def _canonical_semantic_part(
    path: str,
    content: str,
    *,
    normalize_ontology_binding: bool = False,
) -> object:
    if path == ".platform":
        platform = json.loads(content)
        metadata = platform.get("metadata", {})
        return {
            "schemaVersion": platform.get("$schema"),
            "type": metadata.get("type"),
            "displayName": metadata.get("displayName"),
        }
    return _canonical_tmdl(
        content,
        normalize_ontology_binding=normalize_ontology_binding,
    )


def verify_definition_content(
    actual: dict,
    expected: dict,
    *,
    normalize_ontology_binding: bool = False,
) -> list[str]:
    actual_by_path = decode_definition(actual)
    expected_by_path = decode_definition(expected)
    actual_paths = sorted(actual_by_path)
    expected_paths = sorted(expected_by_path)
    if actual_paths != expected_paths:
        missing = sorted(set(expected_paths) - set(actual_paths))
        unexpected = sorted(set(actual_paths) - set(expected_paths))
        raise RuntimeError(
            f"Fabric definition part set differs: missing={missing}, unexpected={unexpected}"
        )
    stale = [
        part_path
        for part_path in expected_paths
        if _canonical_semantic_part(
            part_path,
            actual_by_path[part_path],
            normalize_ontology_binding=normalize_ontology_binding,
        )
        != _canonical_semantic_part(
            part_path,
            expected_by_path[part_path],
            normalize_ontology_binding=normalize_ontology_binding,
        )
    ]
    if stale:
        raise RuntimeError(f"Fabric definition content is stale in parts: {stale}")
    return actual_paths


def verify_definition(bearer: str, workspace_id: str, model_id: str, expected: dict) -> list[str]:
    definition = get_definition(bearer, workspace_id, model_id)
    return verify_definition_content(definition, expected)


def deploy(
    payload_path: Path,
    workspace_id: str,
    *,
    update_existing: bool = False,
    model_id: str | None = None,
) -> dict:
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    display_name = str(payload["displayName"])
    bearer = token()
    existing = select_model(list_models(bearer, workspace_id), display_name, model_id)
    created = existing is None
    if existing is None and model_id:
        raise RuntimeError(f"Cannot create a missing semantic model with explicit ID {model_id}")
    updated = False
    if existing is None:
        status, response, headers = request(
            "POST",
            f"{FABRIC_API}/v1/workspaces/{workspace_id}/semanticModels",
            bearer,
            payload,
        )
        if status == 202:
            wait_operation(bearer, headers["location"])
        existing = select_model(list_models(bearer, workspace_id), display_name)
        if existing is None:
            raise RuntimeError("semantic model was not returned by list after successful creation")
    elif update_existing:
        status, _, headers = request(
            "POST",
            f"{FABRIC_API}/v1/workspaces/{workspace_id}/semanticModels/{existing['id']}/updateDefinition",
            bearer,
            {"definition": payload["definition"]},
        )
        if status == 202:
            wait_operation(bearer, headers["location"])
        updated = True
    parts = verify_definition(bearer, workspace_id, str(existing["id"]), payload["definition"])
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
    parser.add_argument(
        "--model-id",
        help="Explicit semantic model item ID; required when a display name is duplicated",
    )
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    report = deploy(
        Path(args.payload),
        args.workspace_id,
        update_existing=args.update_existing,
        model_id=args.model_id,
    )
    if args.out:
        output = Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

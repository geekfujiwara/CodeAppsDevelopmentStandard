"""OpenAPI 定義からカスタム コネクタ（OAuth: Entra ID、または認証なし）を作成または更新し、コネクタ固有のリダイレクト URI を登録する。

- `apiDefinition.swagger.json` と `apiProperties.json` の `{{NAME}}` を `--var NAME=VALUE` と OAuth 設定ファイルの値で置き換える
- クライアント シークレットは一時ディレクトリのファイルにだけ差し込み、表示しない
- 作成後に Dataverse の connectors から connectorinternalid（shared_...）を読み、
  Entra アプリへ `https://global.consent.azure-apim.net/redirect/<shared_ を除いた ID>` を追加する
- on-behalf-of を有効にする定義では、同じリソースで OBO を有効にした別コネクタが無いことを事前に確認し、
  更新後はランタイム側（PowerApps RP）の公開 OAuth 設定を読み戻す

認証なしのコネクタ（apiProperties の connectionParameters が空。公開サイト・公開 API）は --secret-file を省く。
そのときは、作成前に「GET だけ・https だけ・ホストがテンプレート変数のまま残っていない」ことを確かめる
（任意の宛先へ書き込めるコネクタを作らない）。

作成前に、pac がコネクタ名に使う info.title が英数字・ハイフン・アンダースコアだけかを確かめる
（日本語の題名だと pac が「Connector name must be alphanumeric…」で止まる。表示名の日本語は description に書く）。

OAuth 設定ファイルは mcp-server の configure_connector_oauth.py が出力する JSON
（clientId / clientSecret / scope / resourceUri）。テンプレートで使える値:
  API_APP_ID（clientId）、API_SCOPE（scope）、TENANT_ID（--tenant-id）と --var で渡した値
新規の専用 API 連携は --delegated-oauth で Entra v2 の本人個別同意を使う。

使い方:
  python deploy_connector.py --connector-dir <dir> --secret-file .secrets/<name>.json --tenant-id <tenant> \
      --environment <env-id> --solution <solution> --var FUNCTION_HOST=<app>.azurewebsites.net --var CONNECTOR_TITLE="..." [--connector-id <guid>]
"""

from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
PLACEHOLDER = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")
CREATED = re.compile(r"Connector created with ID ([0-9a-fA-F-]{36})")
VAR = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")
# pac connector create はコネクタ名を info.title から作る（英数字・-・_ のみ、英数字で始まる）
TITLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def render(text: str, values: dict[str, str]) -> str:
    rendered = PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), text)
    missing = sorted(set(PLACEHOLDER.findall(rendered)))
    if missing:
        raise SystemExit(f"未置換のプレースホルダーがあります: {', '.join(missing)}（--var で渡す）")
    return rendered


def parse_vars(items: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for item in items:
        m = VAR.match(item)
        if not m:
            raise SystemExit(f"--var は NAME=VALUE（NAME は大文字スネークケース）: {item}")
        values[m.group(1)] = m.group(2)
    return values


def redirect_uri_for(connector_internal_id: str) -> str:
    if not connector_internal_id.startswith("shared_"):
        raise SystemExit(f"connectorinternalid の形式が想定と異なります: {connector_internal_id}")
    return f"https://global.consent.azure-apim.net/redirect/{connector_internal_id.removeprefix('shared_')}"


def validate_definition(definition: dict, properties: dict) -> bool:
    """作成前の検証。認証なしのコネクタなら True を返す。

    - info.title は pac がコネクタ名に使うので英数字・-・_ だけ（日本語は description へ）
    - 認証なしのコネクタは https・GET だけ（公開ページの読み取り専用。書き込みの操作や http を持たせない）
    """
    title = str((definition.get("info") or {}).get("title", ""))
    if not TITLE.match(title):
        raise SystemExit(
            f"info.title「{title}」は pac がコネクタ名に使うため、英数字・ハイフン・アンダースコアだけにしてください"
            "（例: Contoso-Listing。日本語の説明は info.description に書く）"
        )
    # Code Apps の SDK は JSON 以外の応答（text/html 等）でも、状態コードの応答情報（schema が無くても type "void" で生成される）が
    # あると本文を JSON.parse し、画面では必ず InvalidResponse で失敗する（troubleshooting #15）。応答は "default" だけで宣言する
    for path, item in (definition.get("paths") or {}).items():
        for method, op in item.items():
            if method.lower() == "parameters" or not isinstance(op, dict):
                continue
            types = op.get("produces") or definition.get("produces") or []
            if not types or any(re.search(r"json|^image/|octet-stream|^multipart/", t) for t in types):
                continue
            coded = [s for s in (op.get("responses") or {}) if s != "default"]
            if coded:
                raise SystemExit(
                    f"{method.upper()} {path} は {types} を返すので、応答 {coded} を \"default\" だけにしてください"
                    "（状態コードで宣言すると Code Apps の SDK が本文を JSON として読み、画面で必ず失敗する）"
                )
    body = properties.get("properties", properties)
    if body.get("connectionParameters"):
        return False
    if definition.get("schemes") != ["https"]:
        raise SystemExit("認証なしのコネクタは schemes を [\"https\"] だけにしてください")
    host = str(definition.get("host", ""))
    if not host or "/" in host or host.startswith("http"):
        raise SystemExit(f"host にはホスト名だけを指定してください: {host!r}")
    methods = {m.lower() for item in (definition.get("paths") or {}).values() for m in item if m.lower() != "parameters"}
    if not methods or methods != {"get"}:
        raise SystemExit(f"認証なしのコネクタは GET の操作だけにしてください: {sorted(methods)}")
    return True


def inject_secret(properties: dict, credential: dict, *, delegated: bool = False) -> dict:
    try:
        settings = properties["properties"]["connectionParameters"]["token"]["oAuthSettings"]
    except (KeyError, TypeError) as exc:
        raise SystemExit("apiProperties.json に connectionParameters.token.oAuthSettings がありません") from exc
    if settings.get("identityProvider") != ("oauth2" if delegated else "aad"):
        raise SystemExit("OAuth プロファイルと identityProvider が一致しません。")
    settings["clientSecret"] = credential["clientSecret"]
    return properties


def configure_delegated_oauth(definition: dict, properties: dict, credential: dict, tenant_id: str) -> tuple[str, str, str]:
    sys.path.insert(0, str(SKILLS / "mcp-server" / "scripts"))
    from configure_connector_oauth import delegated_app_ids

    try:
        tenant = str(uuid.UUID(tenant_id))
    except ValueError as exc:
        raise SystemExit("--delegated-oauth には単一テナントの --tenant-id (GUID) が必要です。") from exc
    resource = credential.get("resourceUri") or ""
    scope = credential.get("scope") or ""
    scope_name = scope.removeprefix(f"{resource}/")
    if (scope == scope_name or credential.get("tenantId", "").lower() != tenant
            or not credential.get("clientSecret")):
        raise SystemExit("対象テナントの専用 OAuth クライアント用設定ファイルが必要です。")
    _, client = delegated_app_ids(resource, scope_name, credential.get("clientId") or "")
    body = properties["properties"]
    params = body.get("connectionParameters") or {}
    if set(params) != {"token"} or params["token"].get("type") != "oauthSetting" or body.get("connectionParameterSets"):
        raise SystemExit("--delegated-oauth は oauth-api テンプレートの単一 OAuth 設定で使用してください。")
    definitions = definition.get("securityDefinitions") or {}
    if len(definitions) != 1:
        raise SystemExit("--delegated-oauth は OpenAPI に OAuth の securityDefinitions が 1 件必要です。")
    name, spec = next(iter(definitions.items()))
    if spec.get("type") != "oauth2" or spec.get("flow") != "accessCode":
        raise SystemExit("--delegated-oauth には OAuth の認可コードフローが必要です。")
    origin = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0"
    endpoints = {"authorizationUrl": f"{origin}/authorize", "tokenUrl": f"{origin}/token"}
    security = [{name: [scope]}]
    if any(isinstance(op, dict) and "security" in op and op["security"] != security
           for path in definition["paths"].values() for op in path.values()):
        raise SystemExit("操作別の security が専用委任スコープと異なります。")
    spec.update(endpoints, scopes={scope: scope})
    definition["security"] = security
    params["token"]["oAuthSettings"] = {
        "identityProvider": "oauth2",
        "clientId": client,
        "scopes": [scope, "offline_access"],
        "redirectMode": "GlobalPerConnector",
        "redirectUrl": "https://global.consent.azure-apim.net/redirect",
        "properties": {"IsFirstParty": "False", "IsOnbehalfofLoginSupported": False},
        "customParameters": {key: {"value": value} for key, value in {
            **endpoints, "refreshUrl": endpoints["tokenUrl"],
        }.items()},
    }
    return resource, scope_name, client


def obo_settings(properties: dict) -> tuple[bool, str | None]:
    """apiProperties（properties 直下でも外側でも可）から (OBO 有効か, リソース アプリ ID) を返す。"""
    body = properties.get("properties", properties)
    for param in (body.get("connectionParameters") or {}).values():
        settings = (param or {}).get("oAuthSettings") or {}
        if not settings:
            continue
        supported = (settings.get("properties") or {}).get("IsOnbehalfofLoginSupported") is True
        custom = settings.get("customParameters") or {}
        enabled = str((custom.get("enableOnbehalfOfLogin") or {}).get("value", "")).lower() == "true"
        resource = (custom.get("resourceUri") or {}).get("value") or (settings.get("properties") or {}).get("AzureActiveDirectoryResourceId")
        return supported and enabled, resource
    return False, None


def find_obo_conflicts(rows: list[dict], resource: str, own_connector_id: str | None) -> list[str]:
    """同じリソースで OBO を有効にしている別コネクタの表示名を返す。

    同一環境で同じリソース アプリに OBO を有効にできるコネクタは 1 つだけで、2 つ目の更新は
    Dataverse には保存されるがランタイム（PowerApps RP）へ同期されず、エラーも返らない。
    """
    conflicts = []
    for row in rows:
        if own_connector_id and row.get("connectorid", "").lower() == own_connector_id.lower():
            continue
        try:
            params = json.loads(row.get("connectionparameters") or "{}")
        except json.JSONDecodeError:
            continue
        enabled, other = obo_settings({"connectionParameters": params})
        if enabled and other and other.lower() == resource.lower():
            conflicts.append(f"{row.get('displayname')}（connectorid={row.get('connectorid')}）")
    return conflicts


def _obo_conflicts(resource: str, own_connector_id: str | None) -> list[str]:
    sys.path.insert(0, str(SKILLS / "standard" / "scripts"))
    from auth_helper import api_get  # noqa: PLC0415

    rows = api_get(f"connectors?$select=connectorid,displayname,connectionparameters&$filter=contains(connectionparameters,'{resource}')").get("value", [])
    return find_obo_conflicts(rows, resource, own_connector_id)


def _runtime_mismatches(expected: dict, published: dict, internal_id: str) -> list[str]:
    wanted_params = expected.get("properties", expected).get("connectionParameters") or {}
    actual_params = published.get("connectionParameters") or {}
    if not wanted_params:
        return ["connectionParameters"] if actual_params else []

    wanted = wanted_params["token"]["oAuthSettings"]
    actual = (actual_params.get("token") or {}).get("oAuthSettings") or {}
    if not actual:
        return ["oAuthSettings"]

    differences = [
        key for key in ("identityProvider", "clientId", "redirectMode")
        if key in wanted and wanted[key] != actual.get(key)
    ]
    wanted_obo, wanted_resource = obo_settings(expected)
    actual_obo, actual_resource = obo_settings(published)
    if wanted_obo != actual_obo:
        differences.append("on-behalf-of")
    if wanted_resource is not None and wanted_resource != actual_resource:
        differences.append("resourceUri")
    wanted_custom = wanted.get("customParameters") or {}
    actual_custom = actual.get("customParameters") or {}
    for key in ("tenantId", "loginUri", "authorizationUrl", "tokenUrl", "refreshUrl"):
        if key in wanted_custom and wanted_custom[key].get("value") != (actual_custom.get(key) or {}).get("value"):
            differences.append(key)
    if "scopes" in wanted and set(wanted["scopes"] or []) != set(actual.get("scopes") or []):
        differences.append("scopes")
    redirect = redirect_uri_for(internal_id) if wanted.get("redirectMode") == "GlobalPerConnector" else wanted.get("redirectUrl")
    if redirect is not None and redirect != actual.get("redirectUrl"):
        differences.append("redirectUrl")
    return differences


def _verify_runtime_sync(environment: str, internal_id: str, expected: dict, timeout: int = 90) -> dict:
    """コネクタの実行側設定を読み戻し、不一致の値や資格情報は表示しない。"""
    from create_connection import connector_properties

    deadline = time.monotonic() + timeout
    while True:
        published = connector_properties(environment, internal_id)
        differences = _runtime_mismatches(expected, published, internal_id)
        if not differences:
            print("[sync] ランタイム側に反映済み（公開認証設定が一致）")
            return published
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SystemExit(
                f"[sync] {timeout} 秒待ってもランタイム側の設定が一致しません: {', '.join(differences)}。"
                " Dataverse の保存だけでは利用できません。references/troubleshooting.md の #9・#17 を参照してください。"
            )
        time.sleep(min(10, remaining))


def _run(command: list[str], secret: str = "") -> str:
    res = subprocess.run(command, check=False, text=True, capture_output=True, encoding="utf-8", errors="replace")
    output = (res.stdout or "") + (res.stderr or "")
    if secret:
        output = output.replace(secret, "[redacted]")
    if res.returncode:
        raise SystemExit(output.strip() or "pac connector コマンドが失敗しました")
    return output


def _connector_row(connector_id: str) -> dict:
    sys.path.insert(0, str(SKILLS / "standard" / "scripts"))
    from auth_helper import api_get  # noqa: PLC0415

    return api_get(f"connectors({connector_id})?$select=name,displayname,connectorinternalid")


def _add_redirect(audience: str, uri: str, *, client_id: str = "") -> bool:
    spec = importlib.util.spec_from_file_location("add_redirect", SKILLS / "mcp-server" / "scripts" / "add_connector_redirect_uri.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    module.validate_redirect_uri(uri)
    return module.add_client_redirect_uri(client_id, uri) if client_id else module.add_redirect_uri(audience, uri)


def _delegated_target(args: argparse.Namespace, title: str) -> str:
    sys.path.insert(0, str(SKILLS / "standard" / "scripts"))
    from auth_helper import TENANT_ID, api_get

    if (os.getenv("ENV_ID", "").casefold() != args.environment.casefold()
            or TENANT_ID.casefold() != args.tenant_id.casefold()):
        raise SystemExit("--environment / --tenant-id をプロジェクトの ENV_ID / TENANT_ID と一致させてください。")
    if not args.solution or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", args.solution):
        raise SystemExit("--delegated-oauth には対象ソリューションの一意名（--solution）が必要です。")
    organization = api_get("RetrieveCurrentOrganization(AccessType=Microsoft.Dynamics.CRM.EndpointAccessType'Default')")
    if str(organization.get("Detail", {}).get("EnvironmentId") or "").casefold() != args.environment.casefold():
        raise SystemExit("DATAVERSE_URL の実環境が --environment と異なります。コネクタは変更しません。")
    solutions = api_get(f"solutions?$select=solutionid&$filter=uniquename eq '{args.solution}'&$top=2")["value"]
    if len(solutions) != 1:
        raise SystemExit("対象ソリューションを一意に確認できません。")
    if not args.connector_id:
        matches = api_get(f"connectors?$select=connectorid&$filter=displayname eq '{title}'&$top=1")["value"]
        if matches:
            raise SystemExit("同名コネクタが存在します。再作成せず、対象 ID を確認して --connector-id で続行してください。")
    return str(uuid.UUID(solutions[0]["solutionid"]))


def _require_solution_connector(solution_id: str, connector_id: str) -> None:
    from auth_helper import api_get

    components = api_get("solutioncomponents?$select=objectid"
                         f"&$filter=_solutionid_value eq {solution_id} and objectid eq {connector_id}&$top=1")["value"]
    if not components:
        raise SystemExit("コネクタのソリューション所属を確認できません。接続・接続参照の作成前に修正してください。")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except AttributeError:
        pass
    parser = argparse.ArgumentParser(description="カスタム コネクタを作成または更新する")
    parser.add_argument("--connector-dir", required=True, type=Path)
    parser.add_argument("--secret-file", type=Path, help="configure_connector_oauth.py の出力（認証なしのコネクタでは省く）")
    parser.add_argument("--environment", default=os.getenv("ENV_ID"))
    parser.add_argument("--tenant-id", default=os.getenv("TENANT_ID"))
    parser.add_argument("--solution", default=os.getenv("SOLUTION_NAME"), help="作成時に追加するソリューションの一意名")
    parser.add_argument("--var", action="append", default=[], help="テンプレートの値 NAME=VALUE（複数可）")
    parser.add_argument("--connector-id", help="Dataverse の connectorid（GUID）。--delegated-oauth では既存の公開設定を検証して再開するだけ")
    parser.add_argument("--delegated-oauth", action="store_true", help="専用 OAuth クライアントと Entra v2 の本人個別同意を使う（OBO なし）")
    parser.add_argument("--skip-redirect", action="store_true", help="リダイレクト URI の登録を省く")
    args = parser.parse_args()

    if not args.environment or not args.tenant_id:
        raise SystemExit("--environment と --tenant-id（または .env の ENV_ID / TENANT_ID）が必要です")
    if args.connector_id:
        try:
            args.connector_id = str(uuid.UUID(args.connector_id))
        except ValueError:
            parser.error("--connector-id must be the Dataverse connector GUID")
    if args.delegated_oauth and (not args.secret_file or args.skip_redirect):
        parser.error("--delegated-oauth requires --secret-file and does not allow --skip-redirect")
    credential = json.loads(args.secret_file.read_text(encoding="utf-8")) if args.secret_file else None
    values = {
        **({"API_APP_ID": credential["clientId"], "API_SCOPE": credential.get("scope") or f"api://{credential['clientId']}/.default"} if credential else {}),
        "TENANT_ID": args.tenant_id,
        **parse_vars(args.var),
    }
    for name in ("FUNCTION_HOST", "API_HOST"):
        if name in values and ("/" in values[name] or values[name].startswith("http")):
            raise SystemExit(f"{name} にはホスト名だけを指定してください（例: <app>.azurewebsites.net）")

    pac = shutil.which("pac")
    if not pac and not (args.delegated_oauth and args.connector_id):
        raise SystemExit("pac コマンドが見つかりません")

    solution_id = ""
    client = ""
    output = ""
    with tempfile.TemporaryDirectory(prefix="custom-connector-") as temporary:
        root = Path(temporary)
        definition = root / "apiDefinition.swagger.json"
        definition_text = render((args.connector_dir / "apiDefinition.swagger.json").read_text(encoding="utf-8-sig"), values)
        swagger = json.loads(definition_text)
        properties = json.loads(render((args.connector_dir / "apiProperties.json").read_text(encoding="utf-8-sig"), values))
        no_auth = validate_definition(swagger, properties)
        if args.delegated_oauth:
            resource_uri, scope_name, client = configure_delegated_oauth(swagger, properties, credential, args.tenant_id)
            solution_id = _delegated_target(args, swagger["info"]["title"])
            from configure_connector_oauth import delegated_client
            delegated_client(resource_uri, scope_name, client)
            definition_text = json.dumps(swagger, ensure_ascii=False, indent=2)
        if not no_auth:
            if not credential:
                raise SystemExit("OAuth のコネクタには --secret-file（configure_connector_oauth.py の出力）が必要です")
        elif credential:
            raise SystemExit("認証なしのコネクタに --secret-file は使いません（シークレットを渡さない）")
        expected_obo, resource = obo_settings(properties)
        if expected_obo and resource:
            conflicts = _obo_conflicts(resource, args.connector_id)
            if conflicts:
                raise SystemExit(
                    "同じリソースで on-behalf-of を有効にしたコネクタが既にあります。更新はランタイムに同期されません:\n  "
                    + "\n  ".join(conflicts)
                    + "\n不要なら削除し、必要ならそちらを使う（references/troubleshooting.md）"
                )

        if not (args.delegated_oauth and args.connector_id):
            definition.write_text(definition_text, encoding="utf-8")
            properties_file = root / "apiProperties.json"
            if credential:
                # Keep the read-back expectation free of the secret.
                body = copy.deepcopy(properties)
                inject_secret(body, credential, delegated=args.delegated_oauth)
            else:
                body = properties
            properties_file.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
            command = [pac, "connector"]
            if args.connector_id:
                command += ["update", "--connector-id", args.connector_id]
            else:
                command += ["create"]
                if args.solution:
                    command += ["--solution-unique-name", args.solution]
            command += ["--environment", args.environment, "--api-definition-file", str(definition), "--api-properties-file", str(properties_file)]
            output = _run(command, credential["clientSecret"] if credential else "")

    connector_id = args.connector_id or (CREATED.search(output).group(1) if CREATED.search(output) else None)
    if not connector_id:
        raise SystemExit(f"コネクタ ID を出力から読めませんでした:\n{output.strip()}")
    row = _connector_row(connector_id)
    if solution_id:
        _require_solution_connector(solution_id, connector_id)
        if row.get("displayname") != swagger["info"]["title"]:
            raise SystemExit("コネクタの表示名が定義と異なります。コールバックは登録しません。")
    internal_id = row["connectorinternalid"]
    operation = "再開" if args.delegated_oauth and args.connector_id else "更新" if args.connector_id else "作成"
    print(f"[connector] {operation}: {row.get('displayname')} / connectorid={connector_id} / {internal_id}（clientSecret は表示しません）")
    published = _verify_runtime_sync(args.environment, internal_id, properties)

    if not args.skip_redirect and credential:
        audience = credential.get("resourceUri") or f"api://{credential['clientId']}"
        uri = published["connectionParameters"]["token"]["oAuthSettings"]["redirectUrl"] if client else redirect_uri_for(internal_id)
        changed = _add_redirect(audience, uri, client_id=client)
        print(f"[redirect] {'追加' if changed else '登録済み'}: {uri}")
    print(f"\nconnector: {internal_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

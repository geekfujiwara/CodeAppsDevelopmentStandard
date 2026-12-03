"""Power Platform カスタムコネクタから MCP Server を呼ぶための OAuth 設定を Entra アプリに追加する。

カスタムコネクタは認可コードフローで動くため、API アプリ登録に以下が必要になる。

1. リダイレクト URI ``https://global.consent.azure-apim.net/redirect``（OpenAPI インポート方式の共通値）
2. クライアントシークレット
3. 自分自身のスコープへの ``requiredResourceAccess``（同意を成立させるため）
4. Microsoft Graph の ``User.Read``（無いと同意が AADSTS90008 で失敗する。CLI / API で作ったアプリには付かない）
5. 「Azure API Connections」を公開スコープの事前承認クライアントに追加（on-behalf-of 接続を同意なしで作るため。``--no-obo`` で省略）

オンボーディングウィザードが生成するパス付き Redirect URI は、コネクタ作成後に
``add_connector_redirect_uri.py`` で追加する。

``--connector-client-id`` で専用の単一テナント クライアントを指定すると、
API とは別の登録に必要な委任権限だけを設定する。Graph 権限や OBO の事前承認は追加しない。

シークレットは **標準出力に出さず**、``--secret-out`` のファイルにだけ書き出す。
ファイルは必ず .gitignore の対象に置くこと。既存ファイルは既定で上書きせず、
意図的な更新時だけ ``--rotate-secret`` を指定する。

使い方:
    python .github/skills/mcp-server/scripts/configure_connector_oauth.py --audience api://<app-id> --secret-out .secrets/connector.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "standard" / "scripts"))

from azure_helper import graph_get, graph_patch, graph_post  # noqa: E402
from auth_helper import TENANT_ID  # noqa: E402

CONNECTOR_REDIRECT_URI = "https://global.consent.azure-apim.net/redirect"


def preflight_secret_output(path: Path, rotate_secret: bool) -> str | None:
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "-q", "--", str(path)],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if ignored.returncode == 128:
        # 0 = 除外されている / 1 = 除外されていない / 128 = Git リポジトリ外など判定できない
        raise SystemExit(
            "Git リポジトリ外のため、--secret-out が .gitignore で除外されているか判定できません。"
            "作業フォルダーで `git init` してから .gitignore に保存先（例: .secrets/）を追加してください"
        )
    if ignored.returncode != 0:
        raise SystemExit(f"--secret-out が Git ignore されていません: {path}")
    old_key_id = None
    if path.exists():
        if not path.is_file():
            raise SystemExit(f"--secret-out はファイルを指定してください: {path}")
        if not rotate_secret:
            raise SystemExit(
                f"OAuth 設定ファイルは既に存在します: {path}\n"
                "既存の Client secret を使うか、意図的に更新する場合だけ --rotate-secret を指定してください"
            )
        try:
            with path.open("r+b"):
                pass
            old_key_id = json.loads(path.read_text(encoding="utf-8")).get("keyId")
        except (OSError, json.JSONDecodeError) as exc:
            raise SystemExit(f"既存の OAuth 設定ファイルを安全に置換できません: {path}: {exc}") from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent):
            pass
    except OSError as exc:
        raise SystemExit(f"--secret-out の親フォルダへ書き込めません: {path.parent}: {exc}") from exc
    return old_key_id


def find_application(audience: str) -> dict:
    apps = graph_get(f"/applications?$filter=identifierUris/any(u:u eq '{audience}')")["value"]
    if not apps:
        raise SystemExit(f"identifierUris に {audience} を持つアプリ登録が見つかりません")
    return apps[0]


def delegated_app_ids(audience: str, scope_name: str, client_id: str) -> tuple[str, str]:
    try:
        api_id = str(uuid.UUID(audience.removeprefix("api://")))
        client = str(uuid.UUID(client_id))
    except ValueError as exc:
        raise SystemExit("API とコネクタ クライアントのアプリケーション ID は GUID を指定してください。") from exc
    if audience != f"api://{api_id}" or client == api_id or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", scope_name):
        raise SystemExit("別々の API / OAuth クライアント、API の Application ID URI、明示的な委任スコープが必要です。")
    return api_id, client


def delegated_client(audience: str, scope_name: str, client_id: str, *, configure: bool = False) -> dict:
    api_id, client_id = delegated_app_ids(audience, scope_name, client_id)
    if not TENANT_ID:
        raise SystemExit("専用 OAuth クライアントを設定するには .env の TENANT_ID が必要です。")
    api = graph_get(f"/applications(appId='{api_id}')?$select=appId,api,identifierUris,signInAudience")
    definition = api.get("api") or {}
    scopes = [scope["id"] for scope in definition.get("oauth2PermissionScopes") or []
              if scope.get("value") == scope_name and scope.get("isEnabled") is True]
    if (api.get("appId") != api_id or audience not in (api.get("identifierUris") or [])
            or api.get("signInAudience") != "AzureADMyOrg" or definition.get("requestedAccessTokenVersion") != 2 or len(scopes) != 1):
        raise SystemExit("対象 API は単一テナント・v2 アクセス トークン・有効な専用委任スコープを設定してください。")
    path = (f"/applications(appId='{client_id}')?$select=id,appId,signInAudience,requiredResourceAccess,"
            "isFallbackPublicClient,publicClient,spa")
    client = graph_get(path)
    if (client.get("appId") != client_id or client.get("signInAudience") != "AzureADMyOrg"
            or client.get("isFallbackPublicClient") is True
            or any((client.get(kind) or {}).get("redirectUris") for kind in ("publicClient", "spa"))):
        raise SystemExit("単一テナントのコネクタ専用 confidential client を指定してください。")
    permission = [{"resourceAppId": api_id, "resourceAccess": [{"id": scopes[0], "type": "Scope"}]}]
    current = client.get("requiredResourceAccess") or []
    if current == permission:
        return client
    if configure and not current:
        graph_patch(f"/applications/{client['id']}", {"requiredResourceAccess": permission})
        verified = graph_get(path)
        if verified.get("requiredResourceAccess") == permission:
            return verified
        raise SystemExit("専用委任権限の読み戻しが一致しません。シークレットは発行しません。")
    raise SystemExit("コネクタ クライアントは対象 API の専用委任権限だけが必要です。既存の権限は変更しません。")


def ensure_redirect_uri(app: dict) -> None:
    uris = app.get("web", {}).get("redirectUris", [])
    if CONNECTOR_REDIRECT_URI in uris:
        print("[skip] リダイレクト URI は登録済み")
        return
    graph_patch(f"/applications/{app['id']}", {"web": {"redirectUris": [*uris, CONNECTOR_REDIRECT_URI]}})
    print(f"[app] リダイレクト URI を追加: {CONNECTOR_REDIRECT_URI}")


def ensure_self_permission(app: dict, scope_name: str) -> str:
    scopes = app.get("api", {}).get("oauth2PermissionScopes", [])
    scope = next((s for s in scopes if s["value"] == scope_name), None)
    if not scope:
        raise SystemExit(f"スコープ {scope_name} が公開されていません。configure_entra_api.py を先に実行してください")

    required = app.get("requiredResourceAccess", [])
    entry = next((r for r in required if r["resourceAppId"] == app["appId"]), None)
    if entry and any(a["id"] == scope["id"] for a in entry.get("resourceAccess", [])):
        print("[skip] 自分自身のスコープへの委任アクセスは設定済み")
        return scope["id"]

    access = {"id": scope["id"], "type": "Scope"}
    if entry:
        entry["resourceAccess"].append(access)
    else:
        required.append({"resourceAppId": app["appId"], "resourceAccess": [access]})
    graph_patch(f"/applications/{app['id']}", {"requiredResourceAccess": required})
    print(f"[app] 自分自身のスコープ {scope_name} への委任アクセスを追加")
    return scope["id"]


GRAPH_APP_ID = "00000003-0000-0000-c000-000000000000"
# on-behalf-of ログインでユーザーのトークンを中継する Microsoft のファースト パーティ アプリ「Azure API Connections」
AZURE_API_CONNECTIONS_APP_ID = "fe053c5f-3692-4f14-aef2-ee34fc081cae"


def ensure_obo_preauthorization(app: dict, scope_name: str) -> None:
    """Azure API Connections を、公開スコープの事前承認クライアントに加える（OBO 接続を同意なしで作るため）。

    テナントにサービス プリンシパルが無ければ作る（Learn: Configure OBO authentication for custom connectors）。
    """
    if not graph_get(f"/servicePrincipals?$filter=appId eq '{AZURE_API_CONNECTIONS_APP_ID}'&$select=id")["value"]:
        graph_post("/servicePrincipals", {"appId": AZURE_API_CONNECTIONS_APP_ID})
        print("[app] Azure API Connections のサービス プリンシパルを作成")
    api = app.get("api") or {}
    scope = next((s for s in api.get("oauth2PermissionScopes", []) if s["value"] == scope_name), None)
    if not scope:
        raise SystemExit(f"スコープ {scope_name} が公開されていません。configure_entra_api.py を先に実行してください")
    pre = api.get("preAuthorizedApplications") or []
    entry = next((p for p in pre if p["appId"] == AZURE_API_CONNECTIONS_APP_ID), None)
    if entry and scope["id"] in entry.get("delegatedPermissionIds", []):
        print("[skip] Azure API Connections は事前承認済み")
        return
    if entry:
        entry["delegatedPermissionIds"] = sorted({*entry.get("delegatedPermissionIds", []), scope["id"]})
    else:
        pre.append({"appId": AZURE_API_CONNECTIONS_APP_ID, "delegatedPermissionIds": [scope["id"]]})
    graph_patch(f"/applications/{app['id']}", {"api": {"preAuthorizedApplications": pre}})
    print(f"[app] Azure API Connections をスコープ {scope_name} の事前承認クライアントに追加（on-behalf-of 接続用）")


def ensure_graph_user_read(app: dict) -> None:
    """Microsoft Graph の User.Read（サインインとプロファイル読み取り）を要求に含める。

    コネクタの同意は v1 の認可エンドポイントを使い、アプリが Graph の User.Read を要求していないと
    AADSTS90008（application is misconfigured）で失敗する。ポータルで作ったアプリには既定で付くが、
    `az ad app create` や Graph API で作ったアプリには付かない。
    """
    required = app.setdefault("requiredResourceAccess", [])
    graph = graph_get(f"/servicePrincipals?$filter=appId eq '{GRAPH_APP_ID}'&$select=oauth2PermissionScopes")["value"]
    if not graph:
        raise SystemExit("Microsoft Graph のサービス プリンシパルが見つかりません")
    user_read = next((s for s in graph[0]["oauth2PermissionScopes"] if s["value"] == "User.Read"), None)
    if not user_read:
        raise SystemExit("Microsoft Graph の User.Read スコープが見つかりません")

    entry = next((r for r in required if r["resourceAppId"] == GRAPH_APP_ID), None)
    if entry and any(a["id"] == user_read["id"] for a in entry.get("resourceAccess", [])):
        print("[skip] Microsoft Graph User.Read は設定済み")
        return
    access = {"id": user_read["id"], "type": "Scope"}
    if entry:
        entry["resourceAccess"].append(access)
    else:
        required.append({"resourceAppId": GRAPH_APP_ID, "resourceAccess": [access]})
    graph_patch(f"/applications/{app['id']}", {"requiredResourceAccess": required})
    print("[app] Microsoft Graph User.Read（サインインとプロファイル読み取り）を追加（AADSTS90008 対策）")


def create_secret(app: dict, display_name: str) -> dict:
    return graph_post(
        f"/applications/{app['id']}/addPassword",
        {"passwordCredential": {"displayName": display_name}},
    )


def write_secret_file(path: Path, payload: dict) -> None:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    try:
        if os.name != "nt":
            temporary.chmod(stat.S_IRUSR | stat.S_IWUSR)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    if os.name != "nt":
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)


def remove_secret(app: dict, key_id: str) -> None:
    graph_post(f"/applications/{app['id']}/removePassword", {"keyId": key_id})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audience", default=os.getenv("MCP_API_AUDIENCE"), help="api://<app-id>")
    parser.add_argument("--scope", default=os.getenv("MCP_API_SCOPE_VALUE", "MCP.Access"))
    parser.add_argument("--connector-client-id", help="API と分離した単一テナント OAuth クライアント（本人同意、OBO なし）")
    parser.add_argument("--secret-out", default=".secrets/connector-oauth.json")
    parser.add_argument("--secret-name", default="power-platform-custom-connector")
    parser.add_argument("--rotate-secret", action="store_true", help="既存ファイルを置換して新しい secret を発行する")
    parser.add_argument("--no-obo", action="store_true", help="Azure API Connections の事前承認（on-behalf-of 接続用）を行わない")
    args = parser.parse_args()

    if not args.audience:
        raise SystemExit("--audience または MCP_API_AUDIENCE を指定してください")

    out = Path(args.secret_out)
    old_key_id = preflight_secret_output(out, args.rotate_secret)
    if args.rotate_secret and out.exists() and not old_key_id:
        print("[warning] 既存ファイルに keyId がないため、以前の credential は Entra で手動削除してください")
    if args.connector_client_id:
        app = delegated_client(args.audience, args.scope, args.connector_client_id, configure=True)
        metadata = {"tenantId": TENANT_ID}
    else:
        app = find_application(args.audience)
        ensure_redirect_uri(app)
        ensure_self_permission(app, args.scope)
        ensure_graph_user_read(app)
        if not args.no_obo:
            ensure_obo_preauthorization(find_application(args.audience), args.scope)
        metadata = {"redirectUri": CONNECTOR_REDIRECT_URI}
    secret = create_secret(app, args.secret_name)

    try:
        write_secret_file(
            out,
            {
                "clientId": app["appId"],
                "clientSecret": secret["secretText"],
                "keyId": secret["keyId"],
                "secretExpiresOn": secret["endDateTime"],
                "resourceUri": args.audience,
                "scope": f"{args.audience}/{args.scope}",
                **metadata,
            },
        )
    except OSError as exc:
        try:
            remove_secret(app, secret["keyId"])
        except Exception as rollback_exc:
            raise SystemExit(
                "Client secret の保存とロールバックに失敗しました。Entra で新しい credential を削除してください: "
                f"{rollback_exc}"
            ) from exc
        raise SystemExit(f"Client secret を保存できなかったため、発行した credential を削除しました: {exc}") from exc
    if old_key_id and old_key_id != secret["keyId"]:
        remove_secret(app, old_key_id)
        print("[secret] 以前の credential を削除しました")
    print(f"[secret] {out} に書き出しました（値は表示しません）")
    print(f"[info] clientId={app['appId']} / scope={args.audience}/{args.scope}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

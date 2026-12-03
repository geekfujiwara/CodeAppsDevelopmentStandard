import unittest
from unittest.mock import patch

import configure_connector_oauth as oauth
import add_connector_redirect_uri as redirect
from update_connector_oauth import apply_oauth_credentials


class UpdateConnectorOauthTests(unittest.TestCase):
    def test_injects_exported_secret_and_refresh_scope(self) -> None:
        properties = {
            "properties": {
                "connectionParameters": {
                    "token": {
                        "oAuthSettings": {
                            "clientId": "old-client",
                            "scopes": ["api://example/MCP.Access"],
                        }
                    }
                }
            }
        }

        apply_oauth_credentials(properties, {"clientId": "current-client", "clientSecret": "secret-value"})

        settings = properties["properties"]["connectionParameters"]["token"]["oAuthSettings"]
        self.assertEqual(settings["clientId"], "current-client")
        self.assertEqual(settings["clientSecret"], "secret-value")
        self.assertEqual(settings["scopes"], ["api://example/MCP.Access", "offline_access"])

    def test_overrides_resource_and_scope_for_guid_audience(self):
        properties = {
            "properties": {
                "connectionParameters": {
                    "token": {
                        "oAuthSettings": {
                            "clientId": "old-client",
                            "clientSecret": "old-secret",
                            "properties": {"AzureActiveDirectoryResourceId": "api://example"},
                            "scopes": ["api://example/MCP.Access", "offline_access"],
                        }
                    }
                }
            }
        }

        apply_oauth_credentials(
            properties,
            {"clientId": "new-client", "clientSecret": "new-secret"},
            "00000000-0000-0000-0000-000000000000",
            "00000000-0000-0000-0000-000000000000/MCP.Access",
        )

        settings = properties["properties"]["connectionParameters"]["token"]["oAuthSettings"]
        self.assertEqual(
            settings["properties"]["AzureActiveDirectoryResourceId"],
            "00000000-0000-0000-0000-000000000000",
        )
        self.assertEqual(
            settings["scopes"],
            ["00000000-0000-0000-0000-000000000000/MCP.Access", "offline_access"],
        )

    def test_does_not_duplicate_refresh_scope(self) -> None:
        properties = {
            "properties": {
                "connectionParameters": {
                    "token": {
                        "oAuthSettings": {
                            "scopes": ["api://example/MCP.Access", "offline_access"],
                        }
                    }
                }
            }
        }

        apply_oauth_credentials(properties, {"clientId": "current-client", "clientSecret": "secret-value"})

        scopes = properties["properties"]["connectionParameters"]["token"]["oAuthSettings"]["scopes"]
        self.assertEqual(scopes.count("offline_access"), 1)


class DelegatedClientTests(unittest.TestCase):
    API = "-".join(["1" * 8, "1" * 4, "1" * 4, "1" * 4, "1" * 12])
    CLIENT = "-".join(["2" * 8, "2" * 4, "2" * 4, "2" * 4, "2" * 12])
    SCOPE_ID = "-".join(["3" * 8, "3" * 4, "3" * 4, "3" * 4, "3" * 12])
    SCOPE = "Example.Access"

    def setUp(self):
        self.audience = f"api://{self.API}"
        self.api = {"appId": self.API, "identifierUris": [self.audience], "signInAudience": "AzureADMyOrg",
                    "api": {"requestedAccessTokenVersion": 2, "oauth2PermissionScopes": [
                        {"id": self.SCOPE_ID, "value": self.SCOPE, "isEnabled": True},
                    ]}}
        self.client = {"id": "test-client-object", "appId": self.CLIENT, "signInAudience": "AzureADMyOrg"}
        self.permission = {"requiredResourceAccess": [
            {"resourceAppId": self.API, "resourceAccess": [{"id": self.SCOPE_ID, "type": "Scope"}]},
        ]}

    def test_sets_and_reads_back_only_target_delegated_permission(self):
        with (
            patch.object(oauth, "TENANT_ID", self.API),
            patch.object(oauth, "graph_get", side_effect=[self.api, self.client, {**self.client, **self.permission}]),
            patch.object(oauth, "graph_patch") as write,
        ):
            oauth.delegated_client(self.audience, self.SCOPE, self.CLIENT, configure=True)
        write.assert_called_once_with("/applications/test-client-object", self.permission)

    def test_non_v2_or_broader_existing_permissions_stop_without_mutation(self):
        broader = {**self.client, "requiredResourceAccess": [
            {"resourceAppId": self.API, "resourceAccess": [{"id": self.SCOPE_ID, "type": "Role"}]},
        ]}
        for api, client in (({**self.api, "api": {}}, self.client), (self.api, broader)):
            with (
                patch.object(oauth, "TENANT_ID", self.API),
                patch.object(oauth, "graph_get", side_effect=[api, client]),
                patch.object(oauth, "graph_patch") as write,
                self.assertRaises(SystemExit),
            ):
                oauth.delegated_client(self.audience, self.SCOPE, self.CLIENT, configure=True)
            write.assert_not_called()

    def test_redirect_targets_client_by_app_id_not_resource_uri(self):
        callback = "https://global.consent.azure-apim.net/redirect/example-connector"
        with (
            patch.object(redirect, "graph_get", side_effect=[self.client, {"web": {"redirectUris": [callback]}}]) as read,
            patch.object(redirect, "graph_patch") as write,
        ):
            self.assertTrue(redirect.add_client_redirect_uri(self.CLIENT, callback))
        self.assertIn(f"appId='{self.CLIENT}'", read.call_args_list[0].args[0])
        write.assert_called_once_with("/applications/test-client-object", {"web": {"redirectUris": [callback]}})


if __name__ == "__main__":
    unittest.main()
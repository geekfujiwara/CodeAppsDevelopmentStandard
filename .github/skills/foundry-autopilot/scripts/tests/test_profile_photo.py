"""Profile-photo preparation and Graph read-back stay deterministic."""

from __future__ import annotations

import importlib.util
import asyncio
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import httpx

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1]


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


FETCH = load("fetch_entra_profile_photo")
PHOTO = load("set_agent_user_photo")
DISPLAY = load("set_agent_user_display_name")
PROFILE_TEMPLATE = (
    Path(__file__).resolve().parents[2]
    / "templates"
    / "foundry-autopilot"
    / "__PKG__"
    / "profile_photo.py"
)
PROFILE_SPEC = importlib.util.spec_from_file_location(
    "profile_photo_tool", PROFILE_TEMPLATE
)
PROFILE = importlib.util.module_from_spec(PROFILE_SPEC)
assert PROFILE_SPEC.loader is not None
PROFILE_SPEC.loader.exec_module(PROFILE)


class ProfilePhotoTests(unittest.TestCase):
    def image_bytes(self, size: tuple[int, int], color: str) -> bytes:
        output = io.BytesIO()
        Image.new("RGB", size, color).save(output, format="PNG")
        return output.getvalue()

    def test_entra_photo_is_center_cropped_and_normalized(self):
        normalized, evidence = FETCH.normalize_photo(
            self.image_bytes((320, 160), "blue")
        )
        with Image.open(io.BytesIO(normalized)) as image:
            self.assertEqual(image.size, (648, 648))
            self.assertEqual(image.format, "PNG")
        self.assertEqual(evidence["sourceWidth"], 320)
        self.assertEqual(evidence["sourceHeight"], 160)

    def test_entra_source_must_be_unique_and_photo_must_exist(self):
        response = Mock()
        response.raise_for_status = Mock()
        response.json.return_value = {"value": []}
        graph = Mock()
        graph.get.return_value = response
        with self.assertRaisesRegex(ValueError, "missing or ambiguous"):
            FETCH.resolve_source(graph, "person@example.com")
        response.status_code = 404
        with self.assertRaisesRegex(ValueError, "no profile photo"):
            FETCH.fetch_photo(graph, "person-id")

    def test_uploaded_photo_read_back_matches_the_selected_image(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "profile.png"
            source.write_bytes(self.image_bytes((320, 200), "#336699"))
            expected = PHOTO.to_jpeg(source)
            result = PHOTO.photo_evidence(expected, expected)
        self.assertTrue(result["matches"])
        self.assertEqual(result["width"], PHOTO.PHOTO_SIZE)
        self.assertLess(result["rmsDifference"], 0.1)

    def test_different_photo_is_rejected_before_green_e2e(self):
        with tempfile.TemporaryDirectory() as temporary:
            first = Path(temporary) / "first.png"
            second = Path(temporary) / "second.png"
            first.write_bytes(self.image_bytes((200, 200), "white"))
            second.write_bytes(self.image_bytes((200, 200), "black"))
            result = PHOTO.photo_evidence(
                PHOTO.to_jpeg(first), PHOTO.to_jpeg(second)
            )
        self.assertFalse(result["matches"])

    def test_photo_write_rejects_a_different_agent_identity(self):
        user = {
            "userPrincipalName": "owner@example.com",
            "identityParentId": "different-instance",
        }
        with self.assertRaisesRegex(ValueError, "approved agent user"):
            PHOTO.verify_agent_user(
                user,
                "mol@example.com",
                "expected-instance",
            )

    def test_agent_profile_photo_uses_verified_graph_me_identity(self):
        photo = self.image_bytes((32, 32), "blue")

        async def scenario():
            async def handler(request: httpx.Request) -> httpx.Response:
                if request.url.path.endswith("/me") and "photo" not in request.url.path:
                    return httpx.Response(200, json={"id": "agent-id"})
                if request.url.path.endswith("/me/photo/$value"):
                    return httpx.Response(
                        200,
                        content=photo,
                        headers={"Content-Type": "image/png"},
                    )
                return httpx.Response(500)

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler),
                base_url="https://graph.microsoft.com/v1.0",
            ) as client:
                return await PROFILE.fetch_agent_profile_photo(
                    client, "token", "agent-id"
                )

        data, content_type = asyncio.run(scenario())
        self.assertEqual(data, photo)
        self.assertEqual(content_type, "image/png")

    def test_agent_profile_photo_rejects_owner_or_other_identity(self):
        async def scenario():
            async def handler(request: httpx.Request) -> httpx.Response:
                return httpx.Response(200, json={"id": "owner-id"})

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler),
                base_url="https://graph.microsoft.com/v1.0",
            ) as client:
                await PROFILE.fetch_agent_profile_photo(
                    client, "token", "agent-id"
                )

        with self.assertRaisesRegex(ValueError, "not this hired agent"):
            asyncio.run(scenario())

    def test_agent_display_name_is_patched_and_read_back_exactly(self):
        session = Mock()
        user = {
            "id": "agent-id",
            "displayName": "Mol-agent",
            "userPrincipalName": "mol-agent@example.com",
            "identityParentId": "instance-id",
        }
        session.patch.return_value.raise_for_status = Mock()
        expected = {
            **user,
            "displayName": "Mol",
        }
        with patch.object(
            DISPLAY,
            "resolve_user",
            return_value=expected,
        ):
            actual = DISPLAY.set_display_name(
                session,
                user,
                "Mol",
                expected_upn=user["userPrincipalName"],
                identity_parent_id=user["identityParentId"],
            )
        self.assertEqual(actual["displayName"], "Mol")
        session.patch.assert_called_once_with(
            f"{DISPLAY.GRAPH}/users/agent-id",
            json={"displayName": "Mol"},
            timeout=60,
        )

    def test_display_name_cannot_patch_a_different_identity_tuple(self):
        user = {
            "id": "owner-id",
            "displayName": "Owner",
            "userPrincipalName": "owner@example.com",
            "identityParentId": "",
        }
        with self.assertRaisesRegex(ValueError, "approved"):
            DISPLAY.set_display_name(
                Mock(),
                user,
                "Mol",
                expected_upn="mol@example.com",
                identity_parent_id="instance-id",
            )


if __name__ == "__main__":
    unittest.main()

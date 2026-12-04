"""Profile-photo preparation and Graph read-back stay deterministic."""

from __future__ import annotations

import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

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


if __name__ == "__main__":
    unittest.main()

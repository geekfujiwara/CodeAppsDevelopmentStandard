"""CC0 GLB から KTX2 テクスチャ参照を除き、Code Apps CSP で読める色材質版を作る。"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942
MAGIC = b"glTF"

MATERIAL_COLORS = {
    "equipment_paint": [0.42, 0.55, 0.58, 1],
    "cooler_fins": [0.62, 0.67, 0.65, 1],
    "grating": [0.34, 0.42, 0.42, 1],
    "concrete": [0.58, 0.58, 0.52, 1],
    "insulation_jacket": [0.72, 0.73, 0.70, 1],
}


def chunks(blob: bytes) -> tuple[dict, bytes]:
    magic, version, total = struct.unpack_from("<4sII", blob, 0)
    if magic != MAGIC or version != 2 or total != len(blob):
        raise ValueError("入力は GLB 2.0 形式ではありません。")
    offset = 12
    document = None
    binary = None
    while offset + 8 <= len(blob):
        size, kind = struct.unpack_from("<I4s", blob, offset)
        offset += 8
        payload = blob[offset:offset + size]
        offset += size
        if struct.unpack_from("<I", kind, 0)[0] == JSON_CHUNK:
            document = json.loads(payload.decode("utf-8").rstrip(" \t\r\n\0"))
        elif struct.unpack_from("<I", kind, 0)[0] == BIN_CHUNK:
            binary = payload
    if document is None or binary is None:
        raise ValueError("GLB の JSON / BIN チャンクが不足しています。")
    return document, binary


def prepare(document: dict) -> dict:
    if "KHR_texture_basisu" not in document.get("extensionsUsed", []):
        raise ValueError("KHR_texture_basisu を含まないモデルです。変換対象を確認してください。")
    for material in document.get("materials", []):
        pbr = material.setdefault("pbrMetallicRoughness", {})
        if "baseColorTexture" in pbr and "baseColorFactor" not in pbr:
            pbr["baseColorFactor"] = MATERIAL_COLORS.get(material.get("name"), [0.58, 0.58, 0.58, 1])
        for key in ("baseColorTexture", "metallicRoughnessTexture"):
            pbr.pop(key, None)
        for key in ("normalTexture", "occlusionTexture", "emissiveTexture"):
            material.pop(key, None)
        extensions = material.get("extensions", {})
        extensions.pop("KHR_materials_unlit", None)
        if not extensions:
            material.pop("extensions", None)
    for key in ("images", "textures", "samplers"):
        document.pop(key, None)
    for key in ("extensionsUsed", "extensionsRequired"):
        values = document.get(key)
        if values is not None:
            document[key] = [value for value in values if value != "KHR_texture_basisu"]
            if not document[key]:
                document.pop(key)
    return document


def pack(document: dict, binary: bytes) -> bytes:
    json_bytes = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    json_bytes += b" " * ((-len(json_bytes)) % 4)
    binary += b"\0" * ((-len(binary)) % 4)
    total = 12 + 8 + len(json_bytes) + 8 + len(binary)
    return b"".join([
        struct.pack("<4sII", MAGIC, 2, total),
        struct.pack("<I I", len(json_bytes), JSON_CHUNK),
        json_bytes,
        struct.pack("<I I", len(binary), BIN_CHUNK),
        binary,
    ])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    document, binary = chunks(args.source.read_bytes())
    result = pack(prepare(document), binary)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(result)
    print(f"{args.output}: {len(result)} bytes / sha256 {hashlib.sha256(result).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

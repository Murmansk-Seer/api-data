"""Verify that Pages serves only the current, verified supplement indexes."""

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

RELEASE = "https://github.com/Murmansk-Seer/seerapi/releases/download/seerapi-data-latest"
INDEX = "portrait-corrections-index.json"
UNIFIED_INDEX = "seer-supplement-index.json"
PET_SUPPLEMENT = "jiuqing_supplement.json"
MANIFEST = "portrait-corrections-manifest.json"
MAPPING_INDEX = "portrait-mapping-index.json"
MAPPING = "portrait-mappings.json"
DIGEST = re.compile(r"[0-9a-f]{64}")
LEGACY_PNG = re.compile(r"portrait-[1-9][0-9]*\.png")


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def verified_index(release: dict[str, Any], files: dict[str, bytes]) -> bytes | None:
    assets = {asset["name"]: asset["digest"] for asset in release["assets"]}
    require(
        not release["draft"] and release["tag_name"] == "seerapi-data-latest",
        "Not the public current release",
    )
    for name, raw in files.items():
        require(
            assets.get(name) == "sha256:" + hashlib.sha256(raw).hexdigest(),
            f"Release digest mismatch: {name}",
        )
    legacy_names = {INDEX, MANIFEST}
    legacy = legacy_names.intersection(assets)
    require(not legacy or legacy == legacy_names, "Incomplete legacy index")
    require(legacy_names.intersection(files) == legacy, "Missing legacy index bytes")
    mapping_names = {MAPPING_INDEX, MAPPING}
    declared = mapping_names.intersection(assets)
    require(not declared or declared == mapping_names, "Incomplete mapping generation")
    require(mapping_names.intersection(files) == declared, "Missing mapping generation bytes")
    require(legacy or declared, "No verified portrait generation")
    require(
        legacy or not any(LEGACY_PNG.fullmatch(name) for name in assets),
        "Legacy PNGs remain in the mapping-only release",
    )
    index = json.loads(files[INDEX if legacy else MAPPING_INDEX])
    publication = index["publication"]
    database = publication["database_sha256"]
    require(
        isinstance(database, str)
        and DIGEST.fullmatch(database) is not None
        and assets.get("seerapi-data.sqlite") == "sha256:" + database
        and files["seerapi-data-verified.sha256"].split()
        == [database.encode("ascii"), b"seerapi-data.sqlite"],
        "Portrait index does not describe the current verified database",
    )
    if legacy:
        verify_legacy(index, files[MANIFEST], assets)
    if declared:
        mapping_index = json.loads(files[MAPPING_INDEX])
        mapping = json.loads(files[MAPPING])
        reference = mapping_index["mapping"]
        require(
            mapping_index["format"] == "seer-portrait-mapping-index"
            and mapping_index["version"] == 1
            and mapping_index["publication"] == publication
            and reference["asset"] == MAPPING
            and reference["sha256"] == hashlib.sha256(files[MAPPING]).hexdigest()
            and type(reference["row_count"]) is int
            and reference["row_count"] == len(mapping["rows"]) <= 1024,
            "Mapping generation identity mismatch",
        )
    return files.get(INDEX)


def verify_legacy(index: dict, manifest_bytes: bytes, assets: dict) -> None:
    manifest = json.loads(manifest_bytes)
    reference = index["manifest"]
    require(
        index["format"] == "seer-portrait-corrections-index"
        and index["version"] == 1
        and manifest["format"] == "seer-portrait-corrections"
        and manifest["version"] == 1
        and reference["revision"] == manifest["patch_version"]
        and reference["url"] == f"{RELEASE}/{MANIFEST}"
        and assets[MANIFEST] == "sha256:" + reference["sha256"],
        "Portrait manifest identity mismatch",
    )
    seen = set()
    for row in manifest["corrections"]:
        ident = row["id"]
        replacement = row["replacement"]
        filename = f"portrait-{ident}.png"
        require(
            type(ident) is int
            and ident > 0
            and ident not in seen
            and replacement["path"] == filename
            and DIGEST.fullmatch(replacement["sha256"]) is not None
            and assets.get(filename) == "sha256:" + replacement["sha256"],
            f"Published replacement missing or incorrect: {ident}",
        )
        seen.add(ident)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("site", type=Path)
    args = parser.parse_args()
    marker = "seerapi-data-verified.sha256"
    files = {marker: (args.directory / marker).read_bytes()}
    release = json.loads((args.directory / "release.json").read_bytes())
    declared = {asset["name"] for asset in release["assets"]} & {
        INDEX, MANIFEST, MAPPING_INDEX, MAPPING,
    }
    for name in declared:
        files[name] = (args.directory / name).read_bytes()
    index = verified_index(release, files)
    route = args.site / "v1" / "data" / INDEX
    raw = (args.directory / UNIFIED_INDEX).read_bytes()
    supplement = (args.directory / PET_SUPPLEMENT).read_bytes()
    assets = {asset["name"]: asset["digest"] for asset in release["assets"]}
    for name, content in ((UNIFIED_INDEX, raw), (PET_SUPPLEMENT, supplement)):
        require(
            assets.get(name) == "sha256:" + hashlib.sha256(content).hexdigest(),
            f"Release digest mismatch: {name}",
        )
    reference = json.loads(index if index is not None else files[MAPPING_INDEX])
    unified = json.loads(raw)
    require(
        unified["format"] == "seer-supplement-index"
        and unified["version"] == 1
        and unified["publication"] == reference["publication"],
        "Unified index is not bound to the verified generation",
    )
    expected = [
        {
            "pet_id": json.loads(supplement)["pet"]["id"],
            "kind": "pet_data",
            "revision": "v1",
            "url": f"{RELEASE}/{PET_SUPPLEMENT}",
            "sha256": hashlib.sha256(supplement).hexdigest(),
        },
    ]
    if index is not None:
        expected.extend(
            {
                "pet_id": row["id"],
                "kind": "portrait",
                "display_id": row["id"],
                **reference["manifest"],
            }
            for row in json.loads(files[MANIFEST])["corrections"]
        )
    require(
        unified["items"] == expected,
        "Unified references differ from verified assets",
    )
    if "portrait_mapping" in unified:
        require(MAPPING_INDEX in files, "Missing advertised mapping index")
        mapping = json.loads(files[MAPPING_INDEX])["mapping"]
        require(unified["portrait_mapping"] == {
            "index_url": f"{RELEASE}/{MAPPING_INDEX}",
            "rules_url": f"{RELEASE}/{MAPPING}",
            "verified_url": f"{RELEASE}/{marker}",
            "sha256": mapping["sha256"],
            "row_count": mapping["row_count"],
        }, "Portrait discovery differs from verified mapping assets")
    route.parent.mkdir(parents=True, exist_ok=True)
    if index is not None:
        route.write_bytes(index)
    route.with_name(UNIFIED_INDEX).write_bytes(raw)
    for name in (MAPPING_INDEX, MAPPING):
        if name in files:
            route.with_name(name).write_bytes(files[name])


if __name__ == "__main__":
    main()

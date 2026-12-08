"""The API never advances on stale, changed, or incomplete Release assets."""

import hashlib
import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import verify_portrait_pages as pages
from typing import Any

from verify_portrait_pages import INDEX, MANIFEST, RELEASE, verified_index


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class PortraitPagesTest(unittest.TestCase):
    def fixture(self) -> tuple[dict[str, Any], dict[str, bytes]]:
        png_digest = "2" * 64
        database_digest = "1" * 64
        manifest = json.dumps(
            {
                "format": "seer-portrait-corrections",
                "version": 1,
                "patch_version": "20261207-v1",
                "corrections": [
                    {
                        "id": 823,
                        "replacement": {
                            "path": "portrait-823.png",
                            "sha256": png_digest,
                        },
                    }
                ],
            }
        ).encode()
        index = json.dumps(
            {
                "format": "seer-portrait-corrections-index",
                "version": 1,
                "publication": {"database_sha256": database_digest},
                "manifest": {
                    "revision": "20261207-v1",
                    "sha256": sha(manifest),
                    "url": f"{RELEASE}/{MANIFEST}",
                },
            }
        ).encode()
        files = {
            INDEX: index,
            MANIFEST: manifest,
            "seerapi-data-verified.sha256": (
                f"{database_digest}  seerapi-data.sqlite\n".encode()
            ),
        }
        metadata = {
            "draft": False,
            "tag_name": "seerapi-data-latest",
            "assets": [
                {"name": name, "digest": f"sha256:{checksum}"}
                for name, checksum in {
                    **{k: sha(v) for k, v in files.items()},
                    "portrait-823.png": png_digest,
                    "seerapi-data.sqlite": database_digest,
                }.items()
            ],
        }
        return metadata, files

    def test_preserves_exact_release_bytes(self) -> None:
        release, files = self.fixture()
        self.assertEqual(verified_index(release, files), files[INDEX])

    def test_stale_index_never_reaches_pages(self) -> None:
        release, files = self.fixture()
        release["assets"][-1]["digest"] = "sha256:" + "3" * 64
        with self.assertRaisesRegex(ValueError, "current verified"):
            verified_index(release, files)

    def test_replacement_mismatch_never_reaches_pages(self) -> None:
        release, files = self.fixture()
        release["assets"][-2]["digest"] = "sha256:" + "3" * 64
        with self.assertRaisesRegex(ValueError, "replacement"):
            verified_index(release, files)


class JointPublicationTest(PortraitPagesTest):
    def prepare(self, root: Path) -> tuple[Path, Path]:
        release, files = self.fixture()
        supplement = json.dumps({"pet": {"id": 4543}}).encode()
        legacy = json.loads(files[INDEX])
        row = json.loads(files[MANIFEST])["corrections"][0]
        unified = json.dumps({"format": "seer-supplement-index", "version": 1,
            "publication": legacy["publication"], "items": [
                {"pet_id": 4543, "kind": "pet_data", "revision": "v1",
                 "url": f"{RELEASE}/{pages.PET_SUPPLEMENT}", "sha256": sha(supplement)},
                {"pet_id": row["id"], "kind": "portrait", "display_id": row["id"],
                 **legacy["manifest"]}]}).encode()
        files[pages.UNIFIED_INDEX] = unified
        files[pages.PET_SUPPLEMENT] = supplement
        release["assets"].extend({"name": name, "digest": "sha256:" + sha(files[name])}
                                 for name in (pages.UNIFIED_INDEX, pages.PET_SUPPLEMENT))
        source, site = root / "source", root / "site"
        source.mkdir()
        for name, data in files.items():
            (source / name).write_bytes(data)
        (source / "release.json").write_text(json.dumps(release), encoding="utf-8")
        return source, site

    def add_mapping(self, source: Path) -> None:
        mapping = json.dumps({"rows": [{"display_id": 19}]}).encode()
        publication = json.loads((source / INDEX).read_bytes())["publication"]
        index = json.dumps({"format": "seer-portrait-mapping-index", "version": 1,
            "publication": publication, "mapping": {"asset": pages.MAPPING,
            "sha256": sha(mapping), "row_count": 1}}).encode()
        release_path = source / "release.json"
        release = json.loads(release_path.read_bytes())
        for name, data in ((pages.MAPPING_INDEX, index), (pages.MAPPING, mapping)):
            (source / name).write_bytes(data)
            release["assets"].append({"name": name, "digest": "sha256:" + sha(data)})
        release_path.write_text(json.dumps(release), encoding="utf-8")

    def test_mapping_stages_with_both_existing_indexes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, site = self.prepare(Path(directory))
            self.add_mapping(source)
            self.run_stage(source, site)
            for name in (INDEX, pages.UNIFIED_INDEX, pages.MAPPING_INDEX, pages.MAPPING):
                self.assertEqual((site / "v1/data" / name).read_bytes(), (source / name).read_bytes())

    def test_mapping_only_replaces_legacy_route_and_keeps_jiuqing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, site = self.prepare(Path(directory))
            self.add_mapping(source)
            index_path = source / pages.UNIFIED_INDEX
            index = json.loads(index_path.read_bytes())
            index["items"] = [item for item in index["items"] if item["kind"] == "pet_data"]
            raw = json.dumps(index).encode()
            index_path.write_bytes(raw)
            release_path = source / "release.json"
            release = json.loads(release_path.read_bytes())
            legacy_assets = {INDEX, MANIFEST, "portrait-823.png"}
            next(a for a in release["assets"] if a["name"] == pages.UNIFIED_INDEX)["digest"] = (
                "sha256:" + sha(raw)
            )
            release["assets"] = [a for a in release["assets"] if a["name"] not in {INDEX, MANIFEST}]
            release_path.write_text(json.dumps(release), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Legacy PNGs remain"):
                self.run_stage(source, site)
            self.assertFalse(site.exists())
            release["assets"] = [a for a in release["assets"] if a["name"] not in legacy_assets]
            release_path.write_text(json.dumps(release), encoding="utf-8")
            self.run_stage(source, site)
            self.assertEqual({path.name for path in (site / "v1/data").iterdir()},
                             {pages.UNIFIED_INDEX, pages.MAPPING_INDEX, pages.MAPPING})
            self.assertEqual(json.loads((site / "v1/data" / pages.UNIFIED_INDEX).read_bytes())
                             ["items"][0]["pet_id"], 4543)

    def test_partial_mapping_generation_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, site = self.prepare(Path(directory))
            self.add_mapping(source)
            release_path = source / "release.json"
            release = json.loads(release_path.read_bytes())
            release["assets"] = [a for a in release["assets"] if a["name"] != pages.MAPPING]
            release_path.write_text(json.dumps(release), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Incomplete mapping"):
                self.run_stage(source, site)
            self.assertFalse(site.exists())

    def test_mixed_mapping_generation_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, site = self.prepare(Path(directory))
            self.add_mapping(source)
            index_path = source / pages.MAPPING_INDEX
            index = json.loads(index_path.read_bytes())
            index["publication"]["database_sha256"] = "3" * 64
            raw = json.dumps(index).encode()
            index_path.write_bytes(raw)
            release_path = source / "release.json"
            release = json.loads(release_path.read_bytes())
            next(a for a in release["assets"] if a["name"] == pages.MAPPING_INDEX)["digest"] = "sha256:" + sha(raw)
            release_path.write_text(json.dumps(release), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Mapping generation"):
                self.run_stage(source, site)
            self.assertFalse(site.exists())

    def test_mapping_digest_must_match_index(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, site = self.prepare(Path(directory))
            self.add_mapping(source)
            path = source / pages.MAPPING
            raw = path.read_bytes() + b" "
            path.write_bytes(raw)
            release_path = source / "release.json"
            release = json.loads(release_path.read_bytes())
            next(a for a in release["assets"] if a["name"] == pages.MAPPING)["digest"] = "sha256:" + sha(raw)
            release_path.write_text(json.dumps(release), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Mapping generation"):
                self.run_stage(source, site)
            self.assertFalse(site.exists())

    def run_stage(self, source: Path, site: Path) -> None:
        with patch("sys.argv", ["verify", str(source), str(site)]):
            pages.main()

    def test_both_exact_indexes_stage_and_repeat(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, site = self.prepare(Path(directory))
            self.run_stage(source, site)
            self.run_stage(source, site)
            for name in (INDEX, pages.UNIFIED_INDEX):
                self.assertEqual((site / "v1/data" / name).read_bytes(), (source / name).read_bytes())

    def test_missing_shared_or_mixed_generation_fails_before_staging(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, site = self.prepare(Path(directory))
            shared_path = source / pages.UNIFIED_INDEX
            original = shared_path.read_bytes()
            shared_path.unlink()
            with self.assertRaises(FileNotFoundError):
                self.run_stage(source, site)
            self.assertFalse(site.exists())
            data = json.loads(original)
            data["publication"]["database_sha256"] = "3" * 64
            changed = json.dumps(data).encode()
            shared_path.write_bytes(changed)
            release_path = source / "release.json"
            release = json.loads(release_path.read_bytes())
            next(a for a in release["assets"] if a["name"] == pages.UNIFIED_INDEX)["digest"] = "sha256:" + sha(changed)
            release_path.write_text(json.dumps(release), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "generation"):
                self.run_stage(source, site)
            self.assertFalse(site.exists())

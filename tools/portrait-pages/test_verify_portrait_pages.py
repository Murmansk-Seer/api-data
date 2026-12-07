"""The API never advances on stale, changed, or incomplete Release assets."""

import hashlib
import json
import unittest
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
            "seerapi-v5-verified.sha256": (
                f"{database_digest}  seerapi-data.sqlite\n".encode()
            ),
        }
        metadata = {
            "draft": False,
            "tag_name": "seerapi-data-v5",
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
        with self.assertRaisesRegex(ValueError, "current verified v5"):
            verified_index(release, files)

    def test_replacement_mismatch_never_reaches_pages(self) -> None:
        release, files = self.fixture()
        release["assets"][-2]["digest"] = "sha256:" + "3" * 64
        with self.assertRaisesRegex(ValueError, "replacement"):
            verified_index(release, files)

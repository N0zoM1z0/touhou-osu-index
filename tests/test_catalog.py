import json
import tempfile
import unittest
from pathlib import Path

from touhou_osu.catalog import Catalog, SHARD_ENTRY_LIMIT
from touhou_osu.models import CatalogError, Entry


def entry(beatmapset_id=1, **changes):
    values = {
        "beatmapset_id": beatmapset_id,
        "artist": "ZUN",
        "title": "A Sacred Lot",
        "creator": "Mapper",
        "source": "Touhou Project",
        "status": "ranked",
        "modes": ["osu"],
        "evidence": ["osu_source"],
        "confidence": "verified",
        "last_checked": "2026-08-15",
    }
    values.update(changes)
    return Entry(**values)


class CatalogTests(unittest.TestCase):
    def test_round_trip_is_sorted(self):
        catalog = Catalog([entry(20), entry(3)])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            catalog.save(path)
            raw = json.loads(path.read_text())
            self.assertEqual([item["beatmapset_id"] for item in raw["entries"]], [3, 20])
            self.assertEqual(len(Catalog.load(path).entries), 2)

    def test_load_rejects_unsorted_source(self):
        payload = {"schema_version": 1, "entries": [entry(2).to_dict(), entry(1).to_dict()]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            path.write_text(json.dumps(payload))
            with self.assertRaisesRegex(CatalogError, "sorted"):
                Catalog.load(path)

    def test_sharded_round_trip_uses_stable_id_ranges(self):
        catalog = Catalog([entry(1), entry(24_999), entry(25_000), entry(2_501_234)])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog"
            catalog.save(path)

            self.assertEqual(
                sorted(item.name for item in path.glob("*.json")),
                ["0000000-0099999.json", "2500000-2599999.json"],
            )
            self.assertEqual(set(Catalog.load(path).entries), {1, 24_999, 25_000, 2_501_234})

    def test_load_rejects_id_in_wrong_shard(self):
        payload = {"schema_version": 1, "entries": [entry(25_000).to_dict()]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog"
            path.mkdir()
            (path / "0000000-0024999.json").write_text(json.dumps(payload))
            with self.assertRaisesRegex(CatalogError, "outside its range"):
                Catalog.load(path)

    def test_load_rejects_empty_shard_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog"
            path.mkdir()
            with self.assertRaisesRegex(CatalogError, "empty"):
                Catalog.load(path)

    def test_load_rejects_duplicate_id_in_shard(self):
        duplicate = {
            "schema_version": 1,
            "entries": [entry(1).to_dict(), entry(1).to_dict()],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog"
            path.mkdir()
            (path / "0000000-0024999.json").write_text(json.dumps(duplicate))
            with self.assertRaisesRegex(CatalogError, "duplicate beatmapset_id"):
                Catalog.load(path)

    def test_save_adaptively_splits_oversized_base_range(self):
        catalog = Catalog(entry(value) for value in range(1, SHARD_ENTRY_LIMIT + 2))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog"
            catalog.save(path)
            counts = [
                len(json.loads(shard.read_text())["entries"])
                for shard in path.glob("*.json")
            ]
            self.assertGreater(len(counts), 1)
            self.assertLessEqual(max(counts), SHARD_ENTRY_LIMIT)
            self.assertEqual(len(Catalog.load(path).entries), SHARD_ENTRY_LIMIT + 1)

    def test_load_rejects_manually_oversized_shard(self):
        payload = {
            "schema_version": 1,
            "entries": [entry(value).to_dict() for value in range(1, SHARD_ENTRY_LIMIT + 2)],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog"
            path.mkdir()
            (path / "0000000-0099999.json").write_text(json.dumps(payload))
            with self.assertRaisesRegex(CatalogError, "limit"):
                Catalog.load(path)

    def test_save_removes_obsolete_shard(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog"
            Catalog([entry(1), entry(100_000)]).save(path)
            Catalog([entry(1)]).save(path)
            self.assertFalse((path / "0100000-0199999.json").exists())

    def test_load_rejects_overlapping_parent_and_child_ranges(self):
        parent = {"schema_version": 1, "entries": [entry(75_000).to_dict()]}
        child = {"schema_version": 1, "entries": [entry(1).to_dict()]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog"
            path.mkdir()
            (path / "0000000-0024999.json").write_text(json.dumps(child))
            (path / "0000000-0099999.json").write_text(json.dumps(parent))
            with self.assertRaisesRegex(CatalogError, "overlapping"):
                Catalog.load(path)

    def test_merge_unions_evidence_and_modes(self):
        catalog = Catalog([entry(evidence=["osucollector:1402"], confidence="candidate")])
        merged, changed = catalog.merge(
            entry(evidence=["official_pack:T65"], modes=["mania"], confidence="verified")
        )
        self.assertTrue(changed)
        self.assertEqual(merged.evidence, ["official_pack:T65", "osucollector:1402"])
        self.assertEqual(merged.modes, ["mania", "osu"])
        self.assertEqual(merged.confidence, "verified")

    def test_manual_exclusion_is_sticky(self):
        catalog = Catalog([entry(evidence=["manual:excluded"], confidence="excluded")])
        merged, _ = catalog.merge(entry(evidence=["official_pack:T65"], confidence="verified"))
        self.assertEqual(merged.confidence, "excluded")

    def test_manual_candidate_is_sticky(self):
        catalog = Catalog([entry(evidence=["manual:candidate"], confidence="candidate")])
        merged, _ = catalog.merge(entry(evidence=["tournament:google_sheet:fixture"], confidence="verified"))
        self.assertEqual(merged.confidence, "candidate")
        self.assertIn("manual:candidate", merged.evidence)
        self.assertIn("tournament:google_sheet:fixture", merged.evidence)

    def test_identity_mismatch_quarantine_survives_seed_reimport(self):
        # The next monthly seed refresh must not restore evidence, blank fields,
        # modes or composition metadata belonging to the previous song.
        current = entry(
            artist="cosMo@bousouP",
            title="Oceanus",
            source="Deemo",
            creator="",
            modes=["mania"],
            status="graveyard",
            evidence=["reconcile:identity-mismatch"],
            confidence="candidate",
        )
        catalog = Catalog([current])
        before = current.to_dict()
        stale_seed = entry(
            artist="LeaF",
            title="Arianrhod",
            evidence=["tmc:2nd", "tournament:467"],
            confidence="verified",
            touhou_kind="arrangement",
            origin_games=["Touhou Project"],
            original_themes=["Lunar Clock ~ Luna Dial"],
            last_checked="2026-12-01",
        )
        for _ in range(2):
            merged, changed = catalog.merge(stale_seed, fill_metadata_only=True)
            self.assertFalse(changed)
            self.assertEqual(merged.to_dict(), before)

        # The quarantine must not freeze fresh osu! metadata.
        refreshed, changed = catalog.merge(
            entry(
                artist="cosMo@bousouP",
                title="Oceanus",
                creator="Current Mapper",
                source="Deemo",
                modes=["mania"],
                status="pending",
                evidence=["reconcile:identity-mismatch"],
                confidence="candidate",
                last_checked="2026-12-02",
            )
        )
        self.assertTrue(changed)
        self.assertEqual(refreshed.creator, "Current Mapper")
        self.assertEqual(refreshed.status, "pending")
        self.assertEqual(refreshed.confidence, "candidate")
        self.assertEqual(refreshed.evidence, ["reconcile:identity-mismatch"])

    def test_fill_metadata_only_keeps_existing_osu_metadata(self):
        catalog = Catalog([entry(title="Current Title", source="", status="unknown")])
        merged, changed = catalog.merge(
            entry(title="Cached Title", source="Touhou", status="graveyard", evidence=["osucollector:1"]),
            fill_metadata_only=True,
        )
        self.assertTrue(changed)
        self.assertEqual(merged.title, "Current Title")
        self.assertEqual(merged.source, "Touhou")
        self.assertEqual(merged.status, "graveyard")
        self.assertIn("osucollector:1", merged.evidence)

    def test_evidence_is_required(self):
        with self.assertRaisesRegex(CatalogError, "evidence"):
            entry(evidence=[]).validate()

    def test_explicit_multi_original_provenance_requires_mixed_kind(self):
        with self.assertRaisesRegex(CatalogError, "requires mixed kind"):
            entry(
                evidence=["provenance:arrangement-chronicle-multi-original"],
                touhou_kind="arrangement",
                original_themes=["Theme A", "Theme B"],
            ).validate()

    def test_explicit_multi_original_provenance_requires_multiple_themes(self):
        with self.assertRaisesRegex(CatalogError, "requires multiple themes"):
            entry(
                evidence=["provenance:arrangement-chronicle-multi-original"],
                touhou_kind="mixed",
                original_themes=["Theme A"],
            ).validate()

    def test_multiple_themes_do_not_imply_mixed_without_explicit_component_evidence(self):
        entry(
            touhou_kind="arrangement",
            original_themes=["Flowering Night", "Lunar Clock"],
        ).validate()


if __name__ == "__main__":
    unittest.main()

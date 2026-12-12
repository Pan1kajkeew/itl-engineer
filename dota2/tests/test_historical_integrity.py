from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from dota2 import historical_integrity as integrity


class HistoricalIntegrityManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "runtime"
        self.root.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def _write_gzip(self, relative, payload):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
        return path

    def _create_sqlite(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as db:
            db.execute("PRAGMA user_version=1")
            db.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY, created_at_utc TEXT)")
            db.execute("CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES parent(id), start_time INTEGER)")
            db.execute("INSERT INTO parent VALUES (1, '2026-01-01T00:00:00Z')")
            db.execute("INSERT INTO child VALUES (10, 1, 1767225600)")
        return path

    def test_deterministic_output_and_stable_file_order(self):
        (self.root / "z.json").write_text('{"value":1}', encoding="utf-8")
        (self.root / "a.json").write_text('{"value":2}', encoding="utf-8")
        first = integrity.build_manifest(self.root, created_at_utc="2026-12-10T00:00:00+00:00")
        second = integrity.build_manifest(self.root, created_at_utc="2026-12-10T00:00:00+00:00")
        self.assertEqual(first, second)
        self.assertEqual([x["relative_path"] for x in first["files"]], ["a.json", "z.json"])

    def test_manifest_v2_fingerprints_and_generation_id(self):
        (self.root / "sample.json").write_text('{"value":1}', encoding="utf-8")
        manifest = integrity.build_manifest(self.root, created_at_utc="2026-12-11T00:00:00+00:00", generation_id="generation-1")
        self.assertEqual(manifest["manifest_format_version"], 2)
        self.assertEqual(manifest["generation_id"], "generation-1")
        self.assertEqual(len(manifest["data_fingerprint"]), 64)
        self.assertEqual(len(manifest["manifest_fingerprint"]), 64)
        timestamp_variant = integrity.build_manifest(
            self.root, created_at_utc="2026-12-12T00:00:00+00:00", generation_id="generation-1"
        )
        self.assertEqual(manifest["manifest_fingerprint"], timestamp_variant["manifest_fingerprint"])
        path = Path(self.temp.name) / "manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(integrity._load_manifest(path)["generation_id"], "generation-1")

    def test_manifest_v2_rejects_tampered_fingerprint(self):
        (self.root / "sample.json").write_text('{"value":1}', encoding="utf-8")
        manifest = integrity.build_manifest(self.root)
        manifest["files"][0]["sha256"] = "0" * 64
        path = Path(self.temp.name) / "manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            integrity._load_manifest(path)

    def test_manifest_loader_rejects_duplicate_paths(self):
        path = Path(self.temp.name) / "manifest.json"
        path.write_text(json.dumps({
            "manifest_format_version": 1,
            "files": [{"relative_path": "same"}, {"relative_path": "same"}],
        }), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            integrity._load_manifest(path)

    def test_csv_structural_validation_and_record_count(self):
        (self.root / "sample.csv").write_text("id,name\n1,alpha\n2,beta\n", encoding="utf-8")
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["parsing_status"], "passed")
        self.assertEqual(entry["record_count"], 2)
        self.assertEqual(entry["header_columns"], 2)

    def test_invalid_csv_structure_is_reported(self):
        (self.root / "sample.csv").write_text("id,name\n1,alpha\n2\n", encoding="utf-8")
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["parsing_status"], "failed")

    def test_parquet_without_optional_dependency_is_hash_only(self):
        (self.root / "sample.parquet").write_bytes(b"PAR1not-a-real-parquet-file")
        with patch.dict("sys.modules", {"pyarrow": None, "pyarrow.parquet": None}):
            entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["parsing_status"], "not_verified")
        self.assertEqual(entry["verification_level"], "HASH_ONLY")
        self.assertEqual(entry["row_validation"]["status"], "not_verified")

    def test_parquet_with_pyarrow_decodes_rows_and_validates_metadata(self):
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ImportError:
            self.skipTest("PyArrow is not installed")

        import io

        table = pa.table({"id": [1, 2], "name": ["alpha", "beta"]})
        buffer = io.BytesIO()
        pq.write_table(table, buffer, row_group_size=1)
        (self.root / "sample.parquet").write_bytes(buffer.getvalue())

        entries = integrity.build_manifest(self.root)["files"]
        entry = next(item for item in entries if item["relative_path"] == "sample.parquet")
        self.assertEqual(entry["parsing_status"], "passed")
        self.assertEqual(entry["verification_level"], "FULL_VALIDATION")
        self.assertEqual(entry["record_count"], 2)
        self.assertEqual(entry["row_group_count"], 2)
        self.assertEqual(entry["row_validation"]["status"], "passed")
        self.assertEqual(entry["row_validation"]["decoded_rows"], 2)
        self.assertEqual(entry["row_validation"]["metadata_rows"], 2)
        self.assertEqual(len(entry["schema_fingerprint"]), 64)

        (self.root / "corrupt.parquet").write_bytes(b"PAR1not-a-real-parquet-file")
        entries = integrity.build_manifest(self.root)["files"]
        corrupt = next(item for item in entries if item["relative_path"] == "corrupt.parquet")
        self.assertEqual(corrupt["parsing_status"], "failed")
        self.assertEqual(corrupt["verification_level"], "FAILED")
        self.assertEqual(corrupt["row_validation"]["status"], "failed")

    def test_correct_sha256_and_file_size(self):
        payload = b'{"ok":true}'
        path = self.root / "sample.json"
        path.write_bytes(payload)
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(entry["file_size"], len(payload))

    def test_json_record_count_and_date_range(self):
        path = self.root / "latest.json"
        path.write_text(json.dumps({
            "snapshot_id": "snap-1",
            "captured_at_utc": "2026-12-10T10:00:00Z",
            "matches": [{"match_id": "m1"}, {"match_id": "m2"}],
        }), encoding="utf-8")
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["record_count"], 2)
        self.assertEqual(entry["timestamp_range"]["min_utc"], "2026-12-10T10:00:00+00:00")
        self.assertEqual(entry["timestamp_range"]["max_utc"], "2026-12-10T10:00:00+00:00")

    def test_gzip_decompressed_hash_and_crc(self):
        path = self._write_gzip("historical/top10_map_history.json.gz", {
            "matches": [
                {"match_id": "1", "start_time": 1760000000},
                {"match_id": "2", "start_time": 1761000000},
            ]
        })
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["gzip_integrity"], "passed")
        self.assertEqual(entry["record_count"], 2)
        self.assertEqual(entry["duplicates"]["duplicate_count"], 0)
        self.assertEqual(len(entry["decompressed_sha256"]), 64)
        self.assertTrue(path.is_file())

    def test_gzip_compression_metadata_does_not_break_logical_equivalence(self):
        import io
        payload = b'{"matches":[{"match_id":"1"}]}'
        path = self.root / "same.json.gz"
        def compressed(mtime):
            buffer = io.BytesIO()
            with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=mtime) as stream:
                stream.write(payload)
            return buffer.getvalue()
        path.write_bytes(compressed(1))
        before = integrity.build_manifest(self.root)
        path.write_bytes(compressed(2))
        after = integrity.build_manifest(self.root)
        result = integrity.compare_manifests(before, after)
        self.assertTrue(result["has_changes"])
        self.assertTrue(result["all_common_files_logically_equivalent"])

    def test_gzip_corruption_is_reported(self):
        (self.root / "broken.json.gz").write_bytes(b"\x1f\x8bnot-a-gzip-stream")
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["gzip_integrity"], "failed")
        self.assertEqual(entry["parsing_status"], "failed")

    def test_invalid_json_is_reported_without_exposing_values(self):
        (self.root / "broken.json").write_text('{"private":"DO_NOT_EMIT"', encoding="utf-8")
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["parsing_status"], "failed")
        self.assertNotIn("DO_NOT_EMIT", json.dumps(entry))

    def test_confirmed_business_key_duplicate_detection(self):
        self._write_gzip("historical/top10_map_history.json.gz", {
            "matches": [
                {"match_id": "same", "start_time": 1760000000},
                {"match_id": "same", "start_time": 1760000001},
            ],
            "teams": [],
        })
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["duplicates"]["duplicate_count"], 1)

    def test_unknown_schema_does_not_guess_duplicate_key(self):
        self._write_gzip("historical/other.json.gz", {
            "records": [{"id": "x"}, {"id": "x"}]
        })
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["duplicates"]["status"], "not_verified")

    def test_empty_dataset(self):
        self._write_gzip("historical/top10_map_history.json.gz", {"matches": []})
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["record_count"], 0)
        self.assertEqual(entry["parsing_status"], "passed")

    def test_large_json_dataset(self):
        path = self.root / "large.json"
        path.write_text(json.dumps({"records": [{"id": i} for i in range(5000)]}), encoding="utf-8")
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["record_count"], 5000)

    def test_sqlite_schema_row_count_date_range_and_logical_digest(self):
        self._create_sqlite(self.root / "dota2.sqlite3")
        entry = integrity.build_manifest(self.root)["files"][0]
        db = entry["sqlite"]
        tables = {item["name"]: item for item in db["tables"]}
        self.assertEqual(db["integrity_check"], "passed")
        self.assertEqual(db["foreign_key_check"], "passed")
        self.assertEqual(db["schema_version"], 1)
        self.assertEqual(tables["child"]["row_count"], 1)
        self.assertEqual(tables["child"]["primary_key"][0]["column"], "id")
        self.assertEqual(tables["child"]["date_ranges"]["start_time"]["status"], "verified")
        self.assertEqual(len(tables["child"]["logical_rows_sha256"]), 64)

    def test_sqlite_logical_row_digest_is_independent_of_insert_order(self):
        first = self.root / "first.sqlite3"
        second = self.root / "second.sqlite3"
        for path, rows in (
            (first, [(1, "a"), (2, "b"), (3, "c")]),
            (second, [(3, "c"), (1, "a"), (2, "b")]),
        ):
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT)")
                db.executemany("INSERT INTO sample VALUES (?, ?)", rows)
        a = integrity._inspect_sqlite(first)["tables"][0]["logical_rows_sha256"]
        b = integrity._inspect_sqlite(second)["tables"][0]["logical_rows_sha256"]
        self.assertEqual(a, b)

    def test_sqlite_schema_fingerprint_changes_with_schema(self):
        path = self._create_sqlite(self.root / "dota2.sqlite3")
        first = integrity._inspect_sqlite(path)["schema_fingerprint"]
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE extra (id INTEGER PRIMARY KEY)")
        second = integrity._inspect_sqlite(path)["schema_fingerprint"]
        self.assertNotEqual(first, second)

    def test_sqlite_duplicate_and_null_composite_primary_keys_are_counted(self):
        path = self.root / "composite.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE sample (a TEXT, b TEXT, PRIMARY KEY (a, b))")
            db.executemany("INSERT INTO sample VALUES (?, ?)", [(None, "x"), (None, "x")])
        table = integrity._inspect_sqlite(path)["tables"][0]
        self.assertEqual(table["duplicate_count"], 1)
        self.assertEqual(table["missing_primary_key_count"], 2)
        self.assertEqual(table["duplicate_status"], "verified")

    def test_sqlite_integrity_failure_is_reported(self):
        (self.root / "broken.sqlite3").write_bytes(b"not a database")
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["file_type"], "sqlite")
        self.assertEqual(entry["sqlite"]["parsing_status"], "failed")

    def test_sqlite_foreign_key_failure_is_reported(self):
        path = self.root / "bad.sqlite"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
            db.execute("CREATE TABLE child (parent_id INTEGER REFERENCES parent(id))")
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("INSERT INTO child VALUES (999)")
        result = integrity._inspect_sqlite(path)
        self.assertEqual(result["foreign_key_check"]["status"], "failed")
        self.assertEqual(result["parsing_status"], "failed")

    def test_read_only_source_guarantee(self):
        path = self._create_sqlite(self.root / "dota2.sqlite3")
        before = path.read_bytes()
        integrity.build_manifest(self.root)
        self.assertEqual(path.read_bytes(), before)

    def test_manifest_comparison_added_deleted_changed(self):
        (self.root / "a.json").write_text('{"v":1}', encoding="utf-8")
        before = integrity.build_manifest(self.root)
        (self.root / "a.json").write_text('{"v":2}', encoding="utf-8")
        (self.root / "b.json").write_text('{"v":3}', encoding="utf-8")
        after = integrity.build_manifest(self.root)
        result = integrity.compare_manifests(before, after)
        self.assertEqual(result["added"], ["b.json"])
        self.assertEqual(result["deleted"], [])
        self.assertEqual(result["changed"][0]["relative_path"], "a.json")

    def test_deleted_file_is_detected(self):
        (self.root / "a.json").write_text('{"v":1}', encoding="utf-8")
        before = integrity.build_manifest(self.root)
        (self.root / "a.json").unlink()
        after = integrity.build_manifest(self.root)
        result = integrity.compare_manifests(before, after)
        self.assertEqual(result["deleted"], ["a.json"])

    def test_directory_symlink_is_inventoried_without_following_target(self):
        target = self.root / "target"
        target.mkdir()
        (target / "secret.json").write_text('{"value":"not-followed"}', encoding="utf-8")
        link = self.root / "linked-directory"
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("directory symlinks are unavailable")
        manifest = integrity.build_manifest(self.root)
        paths = {item["relative_path"]: item for item in manifest["files"]}
        self.assertIn("linked-directory", paths)
        self.assertEqual(paths["linked-directory"]["file_type"], "symlink")
        self.assertNotIn("linked-directory/secret.json", paths)

    def test_file_symlink_is_inventoried_without_following_target(self):
        target = self.root / "target.json"
        target.write_text('{"value":1}', encoding="utf-8")
        link = self.root / "linked.json"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("file symlinks are unavailable")
        manifest = integrity.build_manifest(self.root)
        paths = {item["relative_path"]: item for item in manifest["files"]}
        self.assertEqual(paths["linked.json"]["file_type"], "symlink")
        self.assertEqual(paths["linked.json"]["readability_status"], "not_followed")

    def test_zip_crc_validation(self):
        import io
        import zipfile
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("member.json", '{"ok":true}')
        entry = integrity._inspect_zip(self.root / "archive.zip", buffer.getvalue())
        self.assertEqual(entry["zip_integrity"], "passed")
        self.assertEqual(entry["member_count"], 1)

    def test_manifest_contains_no_database_or_json_values(self):
        (self.root / "latest.json").write_text(
            '{"snapshot_id":"snap-secret","token":"NEVER_EMIT_THIS"}', encoding="utf-8"
        )
        self._create_sqlite(self.root / "dota2.sqlite3")
        serialized = json.dumps(integrity.build_manifest(self.root))
        self.assertNotIn("NEVER_EMIT_THIS", serialized)
        self.assertNotIn("snap-secret", serialized)

    def test_verify_manifest_rejects_manifest_inside_source_root(self):
        manifest_path = self.root / "manifest.json"
        manifest_path.write_text('{"manifest_format_version":1,"files":[]}', encoding="utf-8")
        with self.assertRaises(ValueError):
            integrity.verify_manifest(self.root, manifest_path)

    def test_manifest_output_must_be_outside_source_root(self):
        with self.assertRaises(ValueError):
            integrity._outside_root(self.root, self.root / "manifest.json")



    def test_duplicate_json_object_keys_are_reported_as_parse_failure(self):
        path = self.root / "duplicate.json"
        path.write_text('{"records":[],"records":[{"id":"hidden"}]}', encoding="utf-8")
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["parsing_status"], "failed")
        self.assertEqual(entry["error_type"], "ValueError")

    def test_duplicate_nested_gzip_json_object_keys_are_reported_as_parse_failure(self):
        import io
        path = self.root / "duplicate.json.gz"
        payload = b'{"matches":[{"match_id":"first","match_id":"second"}]}'
        buffer = io.BytesIO()
        with gzip.GzipFile(fileobj=buffer, mode="wb") as stream:
            stream.write(payload)
        path.write_bytes(buffer.getvalue())
        entry = integrity.build_manifest(self.root)["files"][0]
        self.assertEqual(entry["gzip_integrity"], "passed")
        self.assertEqual(entry["parsing_status"], "failed")
        self.assertEqual(entry["error_type"], "ValueError")


    def test_manifest_loader_rejects_duplicate_json_object_keys(self):
        path = Path(self.temp.name) / "manifest.json"
        path.write_text(
            '{"manifest_format_version":2,"manifest_format_version":2,"files":[]}',
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "Duplicate JSON object key"):
            integrity._load_manifest(path)

    def test_manifest_builder_rejects_non_string_or_blank_generation_id(self):
        for generation_id in (123, True, "", "   "):
            with self.subTest(generation_id=generation_id):
                with self.assertRaisesRegex(ValueError, "generation_id"):
                    integrity.build_manifest(self.root, generation_id=generation_id)

    def test_manifest_builder_rejects_non_string_project_git_sha(self):
        with self.assertRaisesRegex(ValueError, "project_git_sha"):
            integrity.build_manifest(self.root, project_git_sha=123)

if __name__ == "__main__":
    unittest.main()

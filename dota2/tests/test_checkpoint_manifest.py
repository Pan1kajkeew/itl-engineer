from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import unittest

from dota2.checkpoint_manifest import (
    MANIFEST_MEMBER,
    build_checkpoint_manifest,
    validate_checkpoint_manifest,
)


class CheckpointManifestTests(unittest.TestCase):
    def setUp(self):
        self.required = {"dota2.sqlite3", "fixtures.json", "latest.json"}
        self.optional = {"historical/map.json.gz"}
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT INTO state VALUES ('telegram_update_offset', '91')")
        db.commit()
        self.sqlite_payload = db.serialize()
        db.close()
        self.members = {
            "dota2.sqlite3": self.sqlite_payload,
            "fixtures.json": b'{"fixtures":[]}',
            "latest.json": b'{"snapshot_id":"s1"}',
            "historical/map.json.gz": gzip.compress(bytes([123, 34, 120, 34, 58, 49, 125])),
        }

    def test_round_trip_manifest_and_generation(self):
        raw = build_checkpoint_manifest(
            self.members, generation_id="generation-1",
            required_members=self.required, optional_members=self.optional,
        )
        result = validate_checkpoint_manifest(
            raw, self.members, required_members=self.required,
            optional_members=self.optional,
        )
        self.assertEqual(result["generation_id"], "generation-1")
        self.assertEqual(result["completeness_status"], "COMPLETE")
        self.assertEqual(result["member_count"], 4)

    def test_optional_omission_is_explicit(self):
        members = {key: value for key, value in self.members.items() if key not in self.optional}
        raw = build_checkpoint_manifest(
            members, generation_id="generation-2",
            required_members=self.required, optional_members=self.optional,
        )
        result = validate_checkpoint_manifest(
            raw, members, required_members=self.required,
            optional_members=self.optional,
        )
        self.assertEqual(result["completeness_status"], "PARTIAL_OPTIONAL_ARTIFACTS_MISSING")
        self.assertEqual(result["missing_optional_members"], ["historical/map.json.gz"])

    def test_required_omission_blocks_manifest_creation(self):
        members = {key: value for key, value in self.members.items() if key != "latest.json"}
        with self.assertRaisesRegex(ValueError, "Required"):
            build_checkpoint_manifest(
                members, generation_id="generation-3",
                required_members=self.required, optional_members=self.optional,
            )

    def test_corrupt_json_and_gzip_members_are_rejected(self):
        for name, payload in (("fixtures.json", b"{invalid"), ("historical/map.json.gz", b"\\x1f\\x8bcorrupt")):
            members = dict(self.members)
            members[name] = payload
            with self.assertRaisesRegex(ValueError, "Invalid"):
                build_checkpoint_manifest(members, generation_id="invalid", required_members=self.required, optional_members=self.optional)

    def test_sqlite_manifest_contains_schema_counts_and_logical_digest(self):
        raw = build_checkpoint_manifest(
            self.members, generation_id="sqlite-generation",
            required_members=self.required, optional_members=self.optional,
        )
        manifest = json.loads(raw)
        entry = next(item for item in manifest["files"] if item["relative_path"] == "dota2.sqlite3")
        metadata = entry["logical_metadata"]
        self.assertEqual(metadata["integrity_check"], "ok")
        self.assertEqual(metadata["foreign_key_check"], "empty")
        self.assertEqual(metadata["table_counts"]["state"], 1)
        self.assertEqual(len(metadata["schema_fingerprint"]), 64)
        self.assertEqual(len(metadata["logical_row_digest"]), 64)
        self.assertEqual(metadata["wal_shm_state"], "standalone_backup_no_sidecars")

    def test_invalid_sqlite_member_is_rejected(self):
        members = dict(self.members)
        members["dota2.sqlite3"] = b"SQLite format 3\\x00not-a-database"
        with self.assertRaisesRegex(ValueError, "SQLite"):
            build_checkpoint_manifest(
                members, generation_id="bad-sqlite",
                required_members=self.required, optional_members=self.optional,
            )

    def test_modified_member_is_rejected(self):
        raw = build_checkpoint_manifest(
            self.members, generation_id="generation-4",
            required_members=self.required, optional_members=self.optional,
        )
        changed = dict(self.members)
        changed["latest.json"] = b'{"snapshot_id":"tampered"}'
        with self.assertRaisesRegex(ValueError, "integrity mismatch"):
            validate_checkpoint_manifest(
                raw, changed, required_members=self.required,
                optional_members=self.optional,
            )

    def test_duplicate_manifest_path_is_rejected(self):
        raw = json.loads(build_checkpoint_manifest(
            self.members, generation_id="generation-5",
            required_members=self.required, optional_members=self.optional,
        ))
        raw["files"].append(dict(raw["files"][0]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate_checkpoint_manifest(
                json.dumps(raw).encode(), self.members,
                required_members=self.required, optional_members=self.optional,
            )

    def test_manifest_cannot_hash_itself_or_unsafe_paths(self):
        with self.assertRaisesRegex(ValueError, "itself"):
            build_checkpoint_manifest(
                {MANIFEST_MEMBER: b"x"}, generation_id="g",
                required_members=set(), optional_members=set(),
            )
        unsafe_paths = (
            "../escape", "/absolute", "history//matches.json",
            "history/./matches.json", "history/../matches.json",
            "history\\\\matches.json", "history/", "", "history/\x00bad",
        )
        for unsafe in unsafe_paths:
            with self.subTest(path=unsafe):
                with self.assertRaisesRegex(ValueError, "Unsafe"):
                    build_checkpoint_manifest(
                        {unsafe: b"x"}, generation_id="g",
                        required_members=set(), optional_members=set(),
                    )

    def test_manifest_validation_rejects_noncanonical_path_with_valid_fingerprints(self):
        manifest = json.loads(build_checkpoint_manifest(
            self.members, generation_id="generation-path-validation",
            required_members=self.required, optional_members=self.optional,
        ))
        entry = next(
            item for item in manifest["files"]
            if item["relative_path"] == "historical/map.json.gz"
        )
        original_name = entry["relative_path"]
        unsafe_name = "history//matches.json"
        entry["relative_path"] = unsafe_name
        members = {unsafe_name if name == original_name else name: payload
                   for name, payload in self.members.items()}
        canonical = lambda value: json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        manifest["data_fingerprint"] = hashlib.sha256(canonical(manifest["files"])).hexdigest()
        stable = {
            key: value for key, value in manifest.items()
            if key not in {"manifest_fingerprint", "created_at_utc"}
        }
        manifest["manifest_fingerprint"] = hashlib.sha256(canonical(stable)).hexdigest()
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            validate_checkpoint_manifest(
                canonical(manifest), members,
                required_members=self.required, optional_members=self.optional,
            )



    def _refingerprint(self, manifest):
        canonical = lambda value: json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        manifest["data_fingerprint"] = hashlib.sha256(canonical(manifest["files"])).hexdigest()
        stable = {
            key: value for key, value in manifest.items()
            if key not in {"manifest_fingerprint", "created_at_utc"}
        }
        manifest["manifest_fingerprint"] = hashlib.sha256(canonical(stable)).hexdigest()
        return canonical(manifest)

    def test_manifest_required_optional_contract_must_match_trusted_contract(self):
        manifest = json.loads(build_checkpoint_manifest(
            self.members, generation_id="contract-mismatch",
            required_members=self.required, optional_members=self.optional,
        ))
        manifest["required_members"] = []
        raw = self._refingerprint(manifest)
        with self.assertRaisesRegex(ValueError, "trusted restore contract"):
            validate_checkpoint_manifest(
                raw, self.members, required_members=self.required,
                optional_members=self.optional,
            )

    def test_builder_rejects_required_optional_overlap(self):
        with self.assertRaisesRegex(ValueError, "overlap"):
            build_checkpoint_manifest(
                self.members, generation_id="overlap",
                required_members={"latest.json"}, optional_members={"latest.json"},
            )

    def test_manifest_inventory_summary_is_recomputed(self):
        manifest = json.loads(build_checkpoint_manifest(
            self.members, generation_id="summary-tamper",
            required_members=self.required, optional_members=self.optional,
        ))
        manifest["inventory_summary"]["file_count"] += 1
        with self.assertRaisesRegex(ValueError, "summary mismatch"):
            validate_checkpoint_manifest(
                self._refingerprint(manifest), self.members,
                required_members=self.required, optional_members=self.optional,
            )

    def test_manifest_duplicate_json_keys_are_rejected(self):
        raw = build_checkpoint_manifest(
            self.members, generation_id="duplicate-key",
            required_members=self.required, optional_members=self.optional,
        ).decode("utf-8")
        duplicated = raw.replace(
            '"archive_format_version":2',
            '"archive_format_version":2,"archive_format_version":2',
            1,
        )
        with self.assertRaisesRegex(ValueError, "unique-key"):
            validate_checkpoint_manifest(
                duplicated.encode("utf-8"), self.members,
                required_members=self.required, optional_members=self.optional,
            )

    def test_manifest_rejects_casefold_and_unicode_normalization_collisions(self):
        with self.assertRaisesRegex(ValueError, "colliding"):
            build_checkpoint_manifest(
                {"latest.json": b"a", "LATEST.JSON": b"b"},
                generation_id="case-collision",
                required_members=set(), optional_members={"latest.json", "LATEST.JSON"},
            )
        with self.assertRaisesRegex(ValueError, "Unicode"):
            build_checkpoint_manifest(
                {"caf\u00e9.json": b"a", "cafe\u0301.json": b"b"},
                generation_id="unicode-normalization",
                required_members=set(), optional_members={"caf\u00e9.json", "cafe\u0301.json"},
            )

    def test_manifest_rejects_windows_drive_paths(self):
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            build_checkpoint_manifest(
                {"C:/runtime/state.json": b"{}"}, generation_id="windows-drive",
                required_members=set(), optional_members={"C:/runtime/state.json"},
            )


    def test_builder_rejects_members_outside_required_optional_contract(self):
        members = dict(self.members)
        members["unexpected.bin"] = b"unclassified"
        with self.assertRaisesRegex(ValueError, "Unknown checkpoint members"):
            build_checkpoint_manifest(
                members, generation_id="unknown-member",
                required_members=self.required, optional_members=self.optional,
            )

    def test_manifest_rejects_boolean_format_version(self):
        manifest = json.loads(build_checkpoint_manifest(
            self.members, generation_id="boolean-version",
            required_members=self.required, optional_members=self.optional,
        ))
        manifest["manifest_format_version"] = True
        with self.assertRaisesRegex(ValueError, "Unsupported checkpoint manifest version"):
            validate_checkpoint_manifest(
                self._refingerprint(manifest), self.members,
                required_members=self.required, optional_members=self.optional,
            )


    def test_sqlite_logical_digest_detects_row_change_with_recomputed_file_fingerprint(self):
        raw = build_checkpoint_manifest(
            self.members, generation_id="sqlite-logical-tamper",
            required_members=self.required, optional_members=self.optional,
        )
        manifest = json.loads(raw)
        changed_db = sqlite3.connect(":memory:")
        changed_db.deserialize(self.sqlite_payload)
        changed_db.execute(
            "UPDATE state SET value='92' WHERE key='telegram_update_offset'"
        )
        changed_db.commit()
        changed_payload = changed_db.serialize()
        changed_db.close()
        self.assertEqual(len(changed_payload), len(self.sqlite_payload))

        changed_members = dict(self.members)
        changed_members["dota2.sqlite3"] = changed_payload
        entry = next(
            item for item in manifest["files"]
            if item["relative_path"] == "dota2.sqlite3"
        )
        entry["sha256"] = hashlib.sha256(changed_payload).hexdigest()
        entry["file_size"] = len(changed_payload)
        forged_manifest = self._refingerprint(manifest)

        with self.assertRaisesRegex(ValueError, "validation metadata mismatch"):
            validate_checkpoint_manifest(
                forged_manifest, changed_members,
                required_members=self.required, optional_members=self.optional,
            )

    def test_sqlite_manifest_records_user_version_and_reads_legacy_v2_metadata(self):
        raw = build_checkpoint_manifest(
            self.members, generation_id="sqlite-user-version",
            required_members=self.required, optional_members=self.optional,
        )
        manifest = json.loads(raw)
        entry = next(
            item for item in manifest["files"]
            if item["relative_path"] == "dota2.sqlite3"
        )
        self.assertEqual(entry["logical_metadata"]["user_version"], 0)

        # Early Manifest v2 files did not include user_version. Preserve their
        # compatibility only when every previously defined metadata field matches.
        entry["logical_metadata"].pop("user_version")
        legacy_raw = self._refingerprint(manifest)
        result = validate_checkpoint_manifest(
            legacy_raw, self.members,
            required_members=self.required, optional_members=self.optional,
        )
        self.assertEqual(result["generation_id"], "sqlite-user-version")

    def test_sqlite_user_version_change_is_detected_after_file_refingerprinting(self):
        raw = build_checkpoint_manifest(
            self.members, generation_id="sqlite-version-tamper",
            required_members=self.required, optional_members=self.optional,
        )
        manifest = json.loads(raw)
        changed_db = sqlite3.connect(":memory:")
        changed_db.deserialize(self.sqlite_payload)
        changed_db.execute("PRAGMA user_version=2")
        changed_payload = changed_db.serialize()
        changed_db.close()

        changed_members = dict(self.members)
        changed_members["dota2.sqlite3"] = changed_payload
        entry = next(
            item for item in manifest["files"]
            if item["relative_path"] == "dota2.sqlite3"
        )
        entry["sha256"] = hashlib.sha256(changed_payload).hexdigest()
        entry["file_size"] = len(changed_payload)
        with self.assertRaisesRegex(ValueError, "validation metadata mismatch"):
            validate_checkpoint_manifest(
                self._refingerprint(manifest), changed_members,
                required_members=self.required, optional_members=self.optional,
            )

    def test_sqlite_schema_fingerprint_detects_index_and_trigger_changes(self):
        raw = build_checkpoint_manifest(
            self.members, generation_id="sqlite-schema-tamper",
            required_members=self.required, optional_members=self.optional,
        )
        manifest = json.loads(raw)
        changed_db = sqlite3.connect(":memory:")
        changed_db.deserialize(self.sqlite_payload)
        changed_db.execute("CREATE INDEX idx_state_value ON state(value)")
        changed_db.execute(
            "CREATE TRIGGER state_value_guard BEFORE UPDATE ON state "
            "BEGIN SELECT RAISE(ABORT, 'state update blocked'); END"
        )
        changed_payload = changed_db.serialize()
        changed_db.close()

        changed_members = dict(self.members)
        changed_members["dota2.sqlite3"] = changed_payload
        entry = next(
            item for item in manifest["files"]
            if item["relative_path"] == "dota2.sqlite3"
        )
        entry["sha256"] = hashlib.sha256(changed_payload).hexdigest()
        entry["file_size"] = len(changed_payload)
        with self.assertRaisesRegex(ValueError, "validation metadata mismatch"):
            validate_checkpoint_manifest(
                self._refingerprint(manifest), changed_members,
                required_members=self.required, optional_members=self.optional,
            )



    def test_builder_rejects_non_string_or_blank_generation_id(self):
        for generation_id in (123, True, "", "   "):
            with self.subTest(generation_id=generation_id):
                with self.assertRaisesRegex(ValueError, "generation_id"):
                    build_checkpoint_manifest(
                        self.members, generation_id=generation_id,
                        required_members=self.required, optional_members=self.optional,
                    )

    def test_builder_rejects_non_string_project_git_sha(self):
        with self.assertRaisesRegex(ValueError, "project_git_sha"):
            build_checkpoint_manifest(
                self.members, generation_id="valid-generation",
                project_git_sha=123,
                required_members=self.required, optional_members=self.optional,
            )

if __name__ == "__main__":
    unittest.main()

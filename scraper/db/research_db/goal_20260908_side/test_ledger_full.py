"""A8-a: full-ledger integrity check. Freezes the whole candidate ledger as an
executable assertion: every registered path exists, every registered SHA-256
matches on disk, keys stay ASCII-sorted, and the ledger never registers itself
(so a single write round can converge without a circular hash)."""

from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

SIDE = Path(__file__).resolve().parent


def _ledger() -> dict[str, str]:
    path = SIDE / "candidate_hashes.json"
    return json.loads(path.read_text(encoding="utf-8"))


class LedgerFullVerificationTests(unittest.TestCase):
    def test_all_registered_files_present(self) -> None:
        missing = [key for key in _ledger() if not (SIDE / key).resolve().exists()]
        self.assertEqual(missing, [], f"registered files missing: {missing}")

    def test_all_registered_hashes_match(self) -> None:
        mismatched = []
        for key, expected in _ledger().items():
            path = (SIDE / key).resolve()
            if not path.exists():
                continue
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            if actual != expected:
                mismatched.append(key)
        self.assertEqual(mismatched, [], f"ledger hash drift: {mismatched}")

    def test_ledger_key_order_is_ascii_sorted(self) -> None:
        keys = list(_ledger())
        self.assertEqual(keys, sorted(keys), "ledger keys must stay ASCII-sorted")

    def test_ledger_excludes_itself(self) -> None:
        self.assertNotIn("candidate_hashes.json", _ledger())


if __name__ == "__main__":
    unittest.main()

import io
import json
import unittest
from unittest.mock import Mock, patch

import instagram_preflight as p


class Preflight(unittest.TestCase):
    def test_state_change_and_empty_slot_are_not_ready(self):
        store = Mock()
        initial = ({"files": {}}, "v1")
        store.state.side_effect = [initial, initial, initial, ({"files": {}}, "v2")]
        store.receipts.return_value = []
        day = p.datetime.now(p.JST).date()
        with patch.object(p, "candidate", return_value=None):
            self.assertEqual(p.inspect_slot(store, day)["status"], "not_ready")
            self.assertEqual(p.inspect_slot(store, day)["status"], "state_changed")
        self.assertEqual({c[0] for c in store.mock_calls}, {"state", "receipts"})

    def test_cli_fails_closed_without_echoing_any_details(self):
        for status in ("reviewed", "quality_criteria_updated", "inspect_only", "hash_mismatch", "unverified"):
            out = io.StringIO()
            with (patch.object(p.sys, "argv", ["preflight", "--secret-stdin"]),
                  patch.object(p.sys, "stdin", io.StringIO("PRIVATE")),
                  patch.object(p.sys, "stdout", out),
                  patch.object(p, "inspect_slot", return_value={"status": status}) as inspect):
                if status == "unverified":
                    inspect.side_effect = ValueError("PRIVATE")
                self.assertEqual(p.main(), 0 if status == "reviewed" else 2)
            self.assertEqual(json.loads(out.getvalue()), {"status": status})

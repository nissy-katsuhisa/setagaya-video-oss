import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from suginami_opus import OPUS, run


class JsonLines(unittest.TestCase):
    def check_stream(self, text, newline="\n", model=OPUS, malformed=False):
        events = [{"type": "system", "subtype": "init", "model": OPUS},
                  {"type": "assistant", "message": {"model": model, "text": text}},
                  {"type": "result", "subtype": "success", "is_error": False}]
        lines = [json.dumps(event, ensure_ascii=False) for event in events]
        if malformed:
            lines.insert(1, '{"broken":')
        result = subprocess.CompletedProcess([], 0, newline.join(lines), "")
        with TemporaryDirectory() as tmp, patch.dict("os.environ", {}, clear=True), \
                patch("suginami_opus.cloud_executable", return_value="mock"), \
                patch("suginami_opus.subprocess.run", return_value=result) as process:
            folder = Path(tmp)
            (folder / "opus-brief.md").write_text("fixture")
            summary = run(folder, cloud_api=True)
            process.assert_called_once()
            self.assertTrue(summary["completed"])
            self.assertEqual(summary["actual_models"], [OPUS])

    def test_line_separator(self):
        self.check_stream("first\u2028second")

    def test_paragraph_separator(self):
        self.check_stream("first\u2029second", "\r\n")

    def test_next_line(self):
        self.check_stream("first\u0085second")

    def test_model_mismatch_still_fails(self):
        with self.assertRaisesRegex(ValueError, "実応答モデル"):
            self.check_stream("first\u2028second", model="other")

    def test_broken_record_still_fails(self):
        with self.assertRaises(json.JSONDecodeError):
            self.check_stream("normal", malformed=True)

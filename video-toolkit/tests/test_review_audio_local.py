import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import wave


class Listening(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "package" / "final.mp4"
        self.source.parent.mkdir()
        self.request = self.source.with_name("review-request.json")
        self.output = self.root / "listen"

    def fixture(self, duration="11", video_only=False):
        synthetic = "color=black:s=16x16" if video_only else "anullsrc=r=16000:cl=mono"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", synthetic,
                        "-t", duration, str(self.source)], check=True)
        self.digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.request.write_text(json.dumps({"artifact": {"video": "final.mp4", "video_sha256": self.digest}}))

    def invoke(self, ok=False, path=None):
        args = [sys.executable, str(Path(__file__).resolve().parents[1] / "review_audio_local.py"),
                str(self.request), str(self.output)]
        result = subprocess.run(args, capture_output=True, env={"PATH": os.environ["PATH"] if path is None else path})
        self.assertEqual(result.returncode, 0 if ok else 1)
        if ok:
            self.assertIn(b"listen_required", result.stdout)
        else:
            self.assertIn(b"audio_unverified", result.stderr)

    def test_overlap_and_tail(self):
        self.fixture()
        self.invoke(True)
        self.assertEqual(self.output.stat().st_mode & 0o077, 0)
        manifest = json.loads((self.output / "clips.json").read_text())
        self.assertEqual(manifest["status"], "listen_required")
        self.assertEqual(manifest["video_sha256"], self.digest)
        with wave.open(str(self.output / "full.wav")) as full:
            total = full.getnframes()
        self.assertEqual(manifest["intervals"], [[0,5.5],[5,10.5],[10,total / 16000]])
        self.assertGreaterEqual(total, 176000)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), self.digest)

    def test_bad_hash(self):
        self.fixture("1")
        self.source.write_bytes(b"changed")
        self.invoke()
        self.assertFalse(self.output.exists())

    def test_no_audio(self):
        self.fixture("1", video_only=True)
        self.invoke()
        self.assertFalse(self.output.exists())

    def test_no_decoder(self):
        self.fixture("1")
        self.invoke(path="")
        self.assertFalse(self.output.exists())

    def test_existing_and_sync_paths(self):
        self.fixture("1")
        self.invoke(True)
        self.invoke()
        for base in (self.source.parent, self.root / "local"):
            base.mkdir(exist_ok=True)
            self.output = base / "forbidden"
            self.invoke()
            self.assertFalse(self.output.exists())

    def test_link(self):
        self.fixture("1")
        original = self.source.rename(self.root / "fixture.mp4")
        self.source.symlink_to(original)
        self.invoke()
        self.assertFalse(self.output.exists())

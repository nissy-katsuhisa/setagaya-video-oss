import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

from editorial import questions_from
from suginami_sources import (
    INDEX, MINUTES, QUESTION_FIELDS, RECORDING_FIELDS, discover, download, question_rows,
    read_csv, topic_id, write_csv,
)


def recording_listing():
    return BeautifulSoup("""
        <table>
          <tr><td class="kaigi_date" colspan="4">会議日：令和8年5月22日（本会議）</td></tr>
          <tr><td>一般質問</td><td>青木 議員</td><td>1.学校教育について</td>
              <td><a href="g07_Video_View.asp?SrchID=201">録画</a></td></tr>
          <tr><td class="kaigi_date" colspan="4">会議日：令和8年5月25日（本会議）</td></tr>
          <tr><td>一般質問</td><td>木村 議員</td><td>1.公園の整備について</td>
              <td><a href="g07_Video_View.asp?SrchID=202">録画</a></td></tr>
        </table>
        """, "html.parser")


class SuginamiSourceDates(unittest.TestCase):
    def test_recordings_use_the_date_of_their_own_section(self):
        rows = question_rows(recording_listing(), INDEX)
        self.assertEqual([(row["date"], row["question"]) for row in rows], [
            ("2026-05-22", "学校教育について"),
            ("2026-05-25", "公園の整備について"),
        ])

    def test_rediscovery_corrects_the_date_without_changing_a_legacy_plan_id(self):
        meeting_index = BeautifulSoup(
            '<a href="g07_Video_Search.asp?NitteiID=999">録画一覧</a>', "html.parser")
        second = question_rows(recording_listing(), INDEX)[1]
        legacy = second | {"date": "2026-05-22"}
        identifier = topic_id(legacy)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            queue = folder / "topics.json"
            queue.write_text(json.dumps({"topics": [{
                "topic_id": identifier, "title": legacy["question"],
                "sources": [legacy["official_url"], MINUTES],
            }]}))
            write_csv(folder / "questions.csv", QUESTION_FIELDS[:-1], [legacy])
            with patch("suginami_sources.page", side_effect=[meeting_index, recording_listing()]):
                outcome = discover(folder, queue)

            self.assertEqual(outcome, {"discovered": 2, "added": 1, "queue": 2})
            corrected = next(row for row in read_csv(folder / "questions.csv") if topic_id(row) == identifier)
            self.assertEqual(corrected["date"], "2026-05-25")
            self.assertEqual(questions_from(folder, [], [], "suginami")[identifier]["date"], "2026-05-25")
            topics = json.loads(queue.read_text())["topics"]
            self.assertEqual(sum(item["topic_id"] == identifier for item in topics), 1)
            self.assertFalse(any(item["topic_id"] == topic_id(second) for item in topics))

            (folder / "suginami-202.mp4").write_bytes(b"fixture")
            write_csv(folder / "recordings.csv", RECORDING_FIELDS, [{
                "id": "suginami-202", "date": legacy["date"], "official_url": legacy["recording_url"],
                "type": "archive", "media_file": "suginami-202.mp4", "media_sha256": "checked",
                "duration_s": 10,
            }])
            with patch("suginami_sources.inspect_recording", return_value=("checked", 10)), \
                    patch("suginami_sources.manifest_url") as remote:
                cached = download(folder, identifier)
            self.assertEqual(cached["date"], "2026-05-25")
            self.assertEqual(read_csv(folder / "recordings.csv")[0]["date"], "2026-05-25")
            remote.assert_not_called()

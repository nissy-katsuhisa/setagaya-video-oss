"""Validate the notice and exact minutes entries used for a text-based Suginami reel."""
from datetime import date
import hashlib
import re
from urllib.parse import parse_qs, urlsplit


MODE = "official_minutes"


def text_field(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"公式出典または台本の {key} を記録してください")
    return value.strip()


def source_ids(url):
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    fino, huid = query.get("FINO", []), query.get("HUID", [])
    if (parts.scheme != "https" or parts.netloc != "suginami.gijiroku.com"
            or parts.path != "/voices/voices/cgi/voiweb.exe" or query.get("ACT") != ["203"]
            or len(fino) != 1 or not re.fullmatch(r"[0-9]+", fino[0])
            or len(huid) != 1 or not re.fullmatch(r"[0-9]+", huid[0])
            or parts.fragment != "HUID" + huid[0]):
        raise ValueError("公式会議録の発言へ直接リンクするURLを指定してください")
    return fino[0], huid[0]


def evidence_sources(evidence):
    notice = urlsplit(text_field(evidence, "notice_url"))
    if (notice.scheme != "https" or notice.netloc != "www.city.suginami.tokyo.jp"
            or not re.fullmatch(r"/kugikai/(?:kaigi/daihyouippan/(?:[^/]+/)*|s[0-9]+/)[0-9]+\.html",
                                notice.path)):
        raise ValueError("杉並区の該当定例会の一般質問通告URLを指定してください")
    day = text_field(evidence, "meeting_date")
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("会議日を YYYY-MM-DD で記録してください")
    text_field(evidence, "agenda_heading")
    text_field(evidence, "questioner")
    speeches = (evidence["question"], evidence["answer"])
    for speech in speeches:
        text_field(speech, "speaker")
        text_field(speech, "quote")
    if "".join(speeches[0]["speaker"].split()) != "".join(evidence["questioner"].split()):
        raise ValueError("通告と会議録の質問者の表記を揃えてください")
    question, answer = (text_field(speech, "url") for speech in speeches)
    q_fino, q_huid = source_ids(question)
    a_fino, a_huid = source_ids(answer)
    if q_fino != a_fino or q_huid == a_huid:
        raise ValueError("同じ会議での質問と答弁の発言をそれぞれ指定してください")
    return [notice.geturl(), question, answer]


def verified_topics(document):
    topics = []
    for evidence in document["topics"]:
        urls = evidence_sources(evidence)
        meeting, speech = source_ids(urls[1])
        heading = evidence["agenda_heading"].strip()
        title_key = "".join(heading.split())
        digest = hashlib.sha256(f"{meeting}/{speech}/{title_key}".encode()).hexdigest()[:16]
        topics.append({"topic_id": f"minutes-{digest}", "title": heading, "sources": urls,
                       "official_summary": {"meeting_date": evidence["meeting_date"],
                                            "question_excerpt": text_field(evidence["question"], "quote"),
                                            "answer_excerpt": text_field(evidence["answer"], "quote")}})
    return topics

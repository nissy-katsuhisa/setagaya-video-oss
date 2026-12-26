"""Shared owner criteria and the independent review of a finished reel."""
from datetime import date
import json
from pathlib import Path


CRITERIA = Path(__file__).parent / ".claude/skills/suginami-reel-v2/references/quality-criteria.json"


def owner_criteria():
    criteria = json.loads(CRITERIA.read_text(encoding="utf-8"))
    if not isinstance(criteria, dict) or not criteria or not all(
        isinstance(text, str) and text.strip() for text in criteria.values()
    ):
        raise ValueError("杉並リールの品質基準を確認してください")
    return criteria


def changed_quality_keys(plan, day):
    # Earlier reservations and receipts remain valid for historical reconciliation.
    if day < date(2026, 12, 26):
        return []
    current = owner_criteria()
    saved = plan.get("quality_criteria")
    if not isinstance(saved, dict):
        return sorted(current)
    return sorted(key for key in current.keys() | saved.keys()
                  if key not in current or key not in saved or current[key] != saved[key])


def needs_quality_update(plan, day):
    return bool(changed_quality_keys(plan, day))


def quality_review_request(plan):
    if "quality_criteria" not in plan:
        return {}
    return {
        "quality_criteria": plan["quality_criteria"],
        "flicker_intervals_s": plan.get("flicker_intervals_s", []),
        "quality_review_format": (
            "完成MP4を音付きで確認し、基準の各キーに checks の真偽値と "
            "quality_evidence の {at_s: [実測した秒数], observation: 画面・音の具体的な所見} を返す。"
            "animated_cuts の合格には異なる切替を2か所以上記録する。"
            "steady_render は全編を再生し、flicker_intervals_s の各区間をコマ送りする。合格時は各区間内の秒数と観察を含める。"
            "不合格は修正すべき時刻と状態を書く。"
        ),
    }


def quality_passes(plan, report):
    checks = report.get("checks", {})
    evidence = report.get("quality_evidence", {})
    if not isinstance(evidence, dict) or not isinstance(checks, dict):
        raise ValueError("品質審査の結果と再生位置・所見を記録してください")
    for key in plan["quality_criteria"]:
        item = evidence.get(key)
        if type(checks.get(key)) is not bool or not isinstance(item, dict):
            raise ValueError(f"品質審査 {key} の合否と所見が必要です")
        times, note = item.get("at_s"), item.get("observation")
        if (not isinstance(times, list) or not times
                or not all(type(t) in (int, float) and 0 <= t < plan["duration_seconds"] for t in times)
                or not isinstance(note, str) or not note.strip()):
            raise ValueError(f"品質審査 {key} の真偽と、完成MP4で確認した再生位置・所見が必要です")
        if key == "animated_cuts" and checks[key] and len(set(times)) < 2:
            raise ValueError("品質審査 animated_cuts は、異なるカット切替の再生位置を2か所以上記録してください")
        if key == "steady_render" and checks[key]:
            for start, end in plan.get("flicker_intervals_s", []):
                if not any(start <= t <= end for t in times):
                    raise ValueError(f"品質審査 ちらつき候補 {start}〜{end}秒のコマ送り確認を記録してください")
    return all(checks[key] for key in plan["quality_criteria"])

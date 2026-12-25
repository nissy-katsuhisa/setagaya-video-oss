"""Choose a hypothesis from account performance and saved observations."""
from datetime import date as calendar_date, timedelta
import json
from pathlib import Path
from instagram_d1 import ACCOUNT, METRICS
from instagram_ledger import JST, MINIMUM, THRESHOLDS, WINDOWS, baseline, encode, iso, transaction
from instagram_content import content_examples
from suginami_quality import owner_criteria
from instagram_reference import canonical_reference, confirmed_structure
from instagram_treatment import proposal_text, proposed_change

CYCLE_DAYS = 2

CHANGES = {
    "hook_caption_scale": ("100%", "110%", "冒頭字幕を拡大する"),
    "hook_caption_color": ("white", "yellow", "冒頭字幕を黄色にする"),
    "body_caption_scale": ("100%", "110%", "本文字幕を拡大する"),
}
GOALS = {
    "hook_skip_rate": "冒頭3秒の離脱率が下がる",
    "reach": "リーチ数が増える",
    "suginami_reach": "杉並区への投稿別リーチ数が増える",
}
METRIC_CHANGES = {
    "hook_skip_rate": tuple(CHANGES)[:2],
    "reach": tuple(CHANGES),
    "suginami_reach": tuple(CHANGES),
}


class TopicsUnavailable(ValueError):
    """The production queue needs more checked topics."""


class InvalidHypothesis(ValueError):
    """The submitted proposal needs correction before it can be registered."""


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def references(root: Path, *, flexible=False, structures=None):
    candidates = []
    reports = [(path, read_json(path)) for path in sorted(root.glob("*/analysis.json"))]
    reports.sort(key=lambda item: str(item[1].get("received_at") or ""), reverse=True)
    for path, report in reports:
        url = report.get("url") or report.get("reel_url")
        try:
            canonical_reference(url)
        except ValueError as error:
            raise ValueError(f"参考動画の出典を確認してください（{path}）") from error
        details = {key: report[key] for key in ("title", "focus", "received_at") if report.get(key)}
        if structures is not None and "structure" in report:
            try:
                structures.append(confirmed_structure(report | {"url": url}))
            except (ValueError, TypeError, AttributeError):
                # A partial structure is not evidence. Keep its existing observations usable.
                pass
        for item in report.get("observations", []):
            variable = item.get("variable")
            if not flexible and variable not in CHANGES:
                continue
            start = item.get("start_s", item.get("seconds"))
            end = item.get("end_s", start)
            note = item.get("observation")
            if (type(start) not in (int, float) or type(end) not in (int, float)
                    or not 0 <= start <= end < float("inf") or not isinstance(note, str) or not note.strip()):
                raise ValueError(f"参考リールの秒数と観察内容を確認してください（{path}）")
            if not flexible and item.get("value", CHANGES[variable][1]) != CHANGES[variable][1]:
                continue
            candidates.append({"url": url, "start_s": start, "end_s": end,
                               "observation": note, "variable": variable, **details})
    return candidates


def select_metric(summary, cohorts):
    available = []
    for metric in METRICS:
        for source, group in summary[metric]["by_source"].items():
            posts = cohorts[metric, source]
            values = [post["checkpoints"]["24"]["value"] for post in posts]
            if not values:
                continue
            avg = sum(values) / len(values)
            gap = avg - min(values) if metric == "hook_skip_rate" else max(values) - avg
            # Compare each KPI against its own threshold, in its original unit.
            scale = THRESHOLDS[metric] if metric == "hook_skip_rate" else avg * THRESHOLDS[metric]
            score = gap / scale if scale else 0
            eligible = group["both"] >= MINIMUM
            available.append((eligible, score if eligible else 0, group["both"], metric, source, avg))
    if not available:
        source = max(summary["hook_skip_rate"]["by_source"],
                     key=lambda key: summary["hook_skip_rate"]["by_source"][key]["24h"], default=None)
        return "hook_skip_rate", source, {"reason": "両窓の実測不足。冒頭離脱率を暫定の主指標とする"}
    _, score, count, metric, source, avg = max(
        available, key=lambda row: (*row[:3], -METRICS.index(row[3])))
    return metric, source, {"history_mean_24h": avg, "paired_posts": count, "gap_in_threshold_units": score,
                            "reason": "同じ公開後経過時間の自アカウント実績から選択"}


def previous_feedback(db, now):
    row = db.execute("""
        SELECT e.id, e.metric, e.change_json, k.result_json FROM knowledge k JOIN experiments e ON e.id=k.experiment_id
        WHERE e.account_username=? AND e.created_at>=?
        AND json_extract(k.result_json, '$.comparisons."24"') IS NOT NULL
        AND json_extract(k.result_json, '$.verdict') <> 'inconclusive'
        ORDER BY e.cycle_date DESC LIMIT 1
        """, (ACCOUNT, iso(now - timedelta(days=60)))).fetchone()
    if not row:
        return None
    result = json.loads(row["result_json"])
    return {"experiment_id": row["id"], "metric": row["metric"], "change": json.loads(row["change_json"]),
            "verdict": result["verdict"], "comparison_24h": result["comparisons"]["24"],
            "uncertainty": result["uncertainty"]}


def select_change(db, metric, references_, feedback):
    latest = db.execute("SELECT change_json FROM experiments WHERE account_username=? ORDER BY cycle_date DESC LIMIT 1",
                        (ACCOUNT,)).fetchone()
    last = json.loads(latest[0])["variable"] if latest else None
    choices = METRIC_CHANGES[metric]
    if feedback and feedback["metric"] == metric and feedback["verdict"] in ("unfavorable", "no_clear_difference"):
        choices = tuple(key for key in choices if key != feedback["change"]["variable"]) or choices
    ordered = [key for key in choices if key != last] or choices
    ordered = tuple(ordered) + tuple(key for key in choices if key not in ordered)
    for key in ordered:
        match = next((item for item in references_ if item["variable"] == key), None)
        if match:
            return key, match
    return ordered[0], None


def topics_for_cycle(db, topics, cycle, count=2):
    from editorial import official_url

    selected, seen = [], set()
    used = {row[0] for row in db.execute("""
        SELECT p.topic_id FROM plans p JOIN experiments e ON e.id=p.experiment_id WHERE e.account_username=?
        """, (ACCOUNT,))}
    for topic in topics:
        key = topic["topic_id"]
        title = topic["title"].strip()
        if not isinstance(key, str) or not key.strip() or not title:
            raise ValueError("議題には安定したtopic_idとタイトルを指定してください")
        if key in used or key in seen or topic.get("available_on", "") > cycle:
            continue
        urls = topic["sources"]
        if not isinstance(urls, list) or not urls:
            raise ValueError(f"議題に公式資料のURLを指定してください（{key}）")
        selection = {"topic_id": key, "title": title, "sources": [official_url(url, "suginami") for url in urls]}
        if "official_summary" in topic:
            selection["official_summary"] = topic["official_summary"]
        selected.append(selection)
        seen.add(key)
        if len(selected) == count:
            return selected
    raise TopicsUnavailable(f"公式資料を確認できる未使用の議題を{count}件用意してください")


def interpret_proposal(proposal, cycle, metric, library):
    try:
        if not isinstance(proposal, dict) or proposal.get("cycle_date") != cycle:
            raise ValueError("仮説に今回の実験日（cycle_date）を指定してください")
        if proposal.get("metric") != metric:
            raise ValueError("仮説に今回の主指標を指定してください")
        change = proposed_change(proposal.get("change"))
        why = proposal_text(proposal, "rationale", 800)
        hypothesis = proposal_text(proposal, "hypothesis", 400)
        reference = proposal.get("reference")
        if reference is not None and reference not in library:
            raise ValueError("参考リールは今回の候補にある記録をそのまま指定してください")
    except ValueError as error:
        raise InvalidHypothesis(str(error)) from error
    return change, reference, hypothesis, why


def register(db, now, topics_file, reference_dir, anchor=None, *, proposal=None, require_proposal=False,
             publishing=None, daily=False, occupied_dates=()):
    date = now.astimezone(JST).date()
    cycle = date.isoformat()
    slots = 1 if daily else 2
    with transaction(db):
        if daily:
            if anchor and date < anchor:
                return {"status": "not_due", "date": cycle}
            already_posted = db.execute("""
                SELECT 1 FROM posts WHERE account_username=? AND platform='instagram'
                AND date(published_at, '+9 hours')=? LIMIT 1
            """, (ACCOUNT, cycle)).fetchone()
            if cycle in occupied_dates or already_posted:
                return {"status": "slot_reserved", "dates": [cycle], "publication_occupied": True}
        existing = db.execute("SELECT id FROM experiments WHERE account_username=? AND cycle_date=?",
                              (ACCOUNT, cycle)).fetchone()
        if existing:
            return {"status": "already_registered", "experiment_id": existing["id"]}
        if not daily:
            latest = db.execute("SELECT MAX(cycle_date) FROM experiments WHERE account_username=?",
                                (ACCOUNT,)).fetchone()[0]
            if latest:
                last_cycle = calendar_date.fromisoformat(latest)
                if date < last_cycle + timedelta(days=CYCLE_DAYS):
                    return {"status": "not_due", "date": cycle}
                anchor = max(anchor, last_cycle) if anchor else last_cycle
            if anchor and ((date - anchor).days < 0 or (date - anchor).days % CYCLE_DAYS):
                return {"status": "not_due", "date": cycle}
        flexible = require_proposal or proposal is not None
        if daily or flexible:
            reserved = [row[0] for row in db.execute("""
                SELECT DISTINCT p.planned_date FROM plans p JOIN experiments e ON e.id=p.experiment_id
                WHERE e.account_username=? AND p.planned_date BETWEEN ? AND ? ORDER BY p.planned_date
            """, (ACCOUNT, cycle, (date + timedelta(days=slots - 1)).isoformat()))]
            if reserved:
                return {"status": "slot_reserved", "dates": reserved}
        if not topics_file.is_file():
            raise TopicsUnavailable(f"議題の候補ファイルがありません（{topics_file}）")
        topics = topics_for_cycle(db, read_json(topics_file)["topics"], cycle, slots)
        structures = []
        library = references(reference_dir, flexible=flexible, structures=structures)
        structures = structures[:3]
        summary, cohorts = baseline(db, now)
        metric, source, rationale = select_metric(summary, cohorts)
        feedback = previous_feedback(db, now)
        history = cohorts.get((metric, source), [])
        rationale.update(previous_feedback=feedback, reference_count=len(library))
        policy = {"baseline_days": 60, "baseline_max": 6, "baseline_min": MINIMUM, "primary_hours": 24,
                  "windows": WINDOWS, "deadline_basis": "confirmed_instagram_published_at"}
        if daily:
            policy["posts_per_experiment"] = slots
        if require_proposal and proposal is None:
            return {"status": "waiting_for_hypothesis", "date": cycle,
                    "context": {"quality_criteria": owner_criteria(), "metric": metric, "source": source, "goal": GOALS[metric],
                                "threshold": THRESHOLDS[metric], "measurement": rationale,
                                "baseline": [{key: post.get(key) for key in ("title", "checkpoints")}
                                             for post in history],
                                "content_examples": content_examples(db, now, publishing, metric, source),
                                "references": library, "reference_structures": structures,
                                "topics": topics, "policy": policy}}
        if proposal is None:
            variable, reference = select_change(db, metric, library, feedback)
            before, after, label = CHANGES[variable]
            change = {"variable": variable, "from": before, "to": after}
            hypothesis = f"{label}と、過去の投稿に比べて{GOALS[metric]}と予想する。"
            why = "保存済み参考リールの観察" if reference else "既存制作条件から字幕だけを変更"
        else:
            change, reference, hypothesis, why = interpret_proposal(proposal, cycle, metric, library)
        rationale["change_reason"] = why
        if flexible and structures:
            rationale["reference_structures"] = structures
        experiment = f"suginami-{cycle}"
        db.execute("""
            INSERT INTO experiments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (experiment, ACCOUNT, cycle, iso(now), metric, source, THRESHOLDS[metric],
                  hypothesis, encode(change), encode(reference), encode(rationale), encode(history), encode(policy)))
        for slot, topic in enumerate(topics, 1):
            planned = date + timedelta(days=slot - 1)
            db.execute("""
                INSERT INTO plans (id, experiment_id, slot, planned_date, topic_id, title, sources_json, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'production')
                """, (f"{experiment}-{slot}", experiment, slot, planned.isoformat(), topic["topic_id"],
                      topic["title"], encode(topic["sources"])))
        return {"status": "registered", "experiment_id": experiment, "hypothesis": hypothesis,
                "change": change, "reference": reference, "baseline_count": len(history), "rationale": rationale}


def instructions(db, experiment):
    row = db.execute("SELECT * FROM experiments WHERE id=? AND account_username=?", (experiment, ACCOUNT)).fetchone()
    if row is None:
        raise ValueError("指定された実験IDがありません")
    metadata = {"experiment_id": row["id"], "change": json.loads(row["change_json"]),
                "reference": json.loads(row["reference_json"]), "hypothesis": row["hypothesis"],
                "metric": row["metric"], "policy": json.loads(row["policy_json"])}
    structures = json.loads(row["rationale_json"]).get("reference_structures")
    if structures:
        metadata["reference_structures"] = structures
    return [metadata | {"plan_id": plan["id"], "topic_id": plan["topic_id"], "title": plan["title"],
                        "planned_date": plan["planned_date"], "sources": json.loads(plan["sources_json"])}
            for plan in db.execute("SELECT * FROM plans WHERE experiment_id=? ORDER BY slot", (experiment,))]

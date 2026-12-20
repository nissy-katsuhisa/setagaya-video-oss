"""Export the private ledger projection consumed by the existing Sites grid."""
import json

from instagram_d1 import ACCOUNT, reel_url
from instagram_planning import read_json
from instagram_production import write_json

SITE = "appgprj_6b13d132a4cc819194f35cbf3676d74b"


def cards(db):
    query = """
        SELECT e.*, k.result_json FROM experiments e LEFT JOIN knowledge k ON k.experiment_id=e.id
        WHERE e.account_username=? ORDER BY e.cycle_date DESC
    """
    result = []
    for row in db.execute(query, (ACCOUNT,)):
        evaluated = json.loads(row["result_json"]) if row["result_json"] else None
        evidence = {item["plan_id"]: item for item in evaluated["posts"]} if evaluated else {}
        plans = []
        for plan in db.execute("""
            SELECT p.*, post.published_at, post.permalink
            FROM plans p LEFT JOIN experiment_posts x ON x.plan_id=p.id
            LEFT JOIN posts post ON post.id=x.post_id
            WHERE p.experiment_id=? ORDER BY p.slot
            """, (row["id"],)):
            item = evidence.get(plan["id"], {})
            measurements = item.get("checkpoints", {})
            url = plan["permalink"]
            plans.append({"planId": plan["id"], "title": plan["title"], "date": plan["planned_date"],
                          "publishedAt": plan["published_at"],
                          "status": "published" if plan["published_at"] else plan["status"],
                          "url": url if reel_url(url) else None,
                          "checkpoints": {hour: value["value"] for hour, value in measurements.items()},
                          "checkpointSources": dict.fromkeys(measurements, item.get("source"))})
        display_result = None
        if evaluated and any(plan["status"] == "published" for plan in plans):
            display_result = {key: evaluated[key] for key in ("verdict", "comparisons", "uncertainty", "reasons")}
        card = {"id": row["id"], "date": row["cycle_date"], "hypothesis": row["hypothesis"],
                "posts": plans, "change": json.loads(row["change_json"]),
                "baselineCount": len(json.loads(row["baseline_json"])),
                "metric": row["metric"], "result": display_result}
        if json.loads(row["policy_json"]).get("posts_per_experiment") == 1:
            card["cadenceDays"] = 1
        result.append(card)
    return result


def export_sites(db, checkout):
    manifest = read_json(checkout / ".openai" / "hosting.json")
    if manifest.get("project_id") != SITE or manifest.get("static", {}).get("directory") != "dist":
        raise ValueError("既存の杉並区議会Sitesのチェックアウトを指定してください")
    output = checkout / "dist" / "hypotheses.json"
    existing = read_json(output) if output.exists() else {"hypotheses": []}
    exported = cards(db)
    ids = {card["id"] for card in exported}
    merged = exported + [card for card in existing["hypotheses"] if card.get("id") not in ids]
    merged.sort(key=lambda card: card["date"], reverse=True)
    updated = {**existing, "hypotheses": merged}
    changed = updated != existing
    if changed:
        write_json(output, updated)
    return {"site": SITE, "cards": len(merged), "changed": changed, "path": str(output)}

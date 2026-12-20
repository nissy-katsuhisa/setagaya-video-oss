"""Persist scoped observations, pre-registered experiments, and evaluation evidence."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from instagram_d1 import ACCOUNT, METRICS, reel_url

JST = ZoneInfo("Asia/Tokyo")
WINDOWS = {24: 28, 72: 76}
LIMIT = 6
MINIMUM = 2
THRESHOLDS = {"hook_skip_rate": 3, "reach": .10, "suginami_reach": .10}
UNCERTAINTY = (
    "議題が異なる2本と過去投稿との比較。少数標本で、曜日・投稿時間帯・配信条件・"
    "視聴者構成の差を統制していないため、変更の因果効果は断定できない。"
)
DAILY_UNCERTAINTY = (
    "1本の投稿と過去の投稿との差を記録した参考値。話題・曜日・配信条件などが異なるため、"
    "仮説の効果を判断するには追加の観測が必要。"
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY, platform TEXT NOT NULL, account_username TEXT NOT NULL,
    platform_post_id TEXT NOT NULL, published_at TEXT NOT NULL, permalink TEXT, title TEXT, distribution TEXT,
    UNIQUE (platform, account_username, platform_post_id)
);
CREATE TABLE IF NOT EXISTS metric_snapshots (
    id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL REFERENCES posts(id),
    source TEXT NOT NULL, observed_at TEXT NOT NULL, UNIQUE (post_id, source, observed_at)
);
CREATE TABLE IF NOT EXISTS instagram_reel_metrics (
    snapshot_id INTEGER PRIMARY KEY REFERENCES metric_snapshots(id),
    hook_skip_rate REAL, reach INTEGER, suginami_reach INTEGER
);
CREATE TABLE IF NOT EXISTS experiments (
    id TEXT PRIMARY KEY, account_username TEXT NOT NULL, cycle_date TEXT NOT NULL,
    created_at TEXT NOT NULL, metric TEXT NOT NULL, source TEXT, threshold REAL NOT NULL,
    hypothesis TEXT NOT NULL, change_json TEXT NOT NULL, reference_json TEXT, rationale_json TEXT NOT NULL,
    baseline_json TEXT NOT NULL, policy_json TEXT NOT NULL, UNIQUE (account_username, cycle_date)
);
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments(id), slot INTEGER NOT NULL,
    planned_date TEXT NOT NULL, topic_id TEXT NOT NULL, title TEXT NOT NULL, sources_json TEXT NOT NULL,
    status TEXT NOT NULL, artifact_json TEXT, review_json TEXT,
    UNIQUE (experiment_id, slot), UNIQUE (experiment_id, topic_id)
);
CREATE TABLE IF NOT EXISTS experiment_posts (
    plan_id TEXT PRIMARY KEY REFERENCES plans(id), post_id INTEGER NOT NULL UNIQUE REFERENCES posts(id),
    linked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge (
    experiment_id TEXT PRIMARY KEY REFERENCES experiments(id),
    evaluated_at TEXT NOT NULL, result_json TEXT NOT NULL
);
"""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def time(value):
    if not isinstance(value, str):
        raise ValueError("時刻にはタイムゾーン付きのISO 8601文字列が必要です")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("時刻にはタイムゾーンを付けてください")
    return parsed.astimezone(timezone.utc)


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def metric_value(row, key):
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    if key == "hook_skip_rate":
        return float(value) if value <= 100 else None
    return int(value) if int(value) == value else None


@contextmanager
def ledger(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    try:
        yield db
    finally:
        db.close()


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def sync(db, rows):
    media, observations = set(), set()
    with transaction(db):
        for row in rows:
            identifier = row["media_id"]
            if not isinstance(identifier, str) or not identifier.strip():
                raise ValueError("D1の media_id は CAST(... AS TEXT) で取得してください")
            if not row.get("published_at"):
                continue
            published = time(row["published_at"])
            info = (identifier, iso(published), row.get("permalink"), row.get("title"), row.get("distribution"))
            post_id, = db.execute("""
                INSERT INTO posts (platform, account_username, platform_post_id, published_at, permalink, title, distribution)
                VALUES ('instagram', ?, ?, ?, ?, ?, ?)
                ON CONFLICT (platform, account_username, platform_post_id) DO UPDATE SET
                    published_at=excluded.published_at, permalink=COALESCE(excluded.permalink, posts.permalink),
                    title=COALESCE(excluded.title, posts.title), distribution=COALESCE(excluded.distribution, posts.distribution)
                RETURNING id""", (ACCOUNT, *info)).fetchone()
            media.add(identifier)
            if row.get("observed_at") is None:
                continue
            observed = time(row["observed_at"])
            if observed < published:
                continue
            source = row.get("source")
            if not isinstance(source, str) or not source.strip():
                raise ValueError("D1の各観測には取得元 source が必要です")
            source = source.strip()
            snapshot_id, = db.execute("""
                INSERT INTO metric_snapshots (post_id, source, observed_at) VALUES (?, ?, ?)
                ON CONFLICT (post_id, source, observed_at) DO UPDATE SET observed_at=excluded.observed_at
                RETURNING id""", (post_id, source, iso(observed))).fetchone()
            db.execute("""
                INSERT INTO instagram_reel_metrics VALUES (?, ?, ?, ?)
                ON CONFLICT (snapshot_id) DO UPDATE SET
                    hook_skip_rate=COALESCE(excluded.hook_skip_rate, instagram_reel_metrics.hook_skip_rate),
                    reach=COALESCE(excluded.reach, instagram_reel_metrics.reach),
                    suginami_reach=COALESCE(excluded.suginami_reach, instagram_reel_metrics.suginami_reach)
                """, (snapshot_id, *(metric_value(row, key) for key in METRICS)))
            observations.add(snapshot_id)
    return {"posts": len(media), "snapshots": len(observations)}


def checkpoints(db, now, *, since=None, post_id=None):
    """Pick the first non-missing measurement per KPI within each elapsed-time window."""
    filters = ["p.account_username = ?", "p.platform = 'instagram'",
               "julianday(s.observed_at) <= julianday(?)"]
    params = [ACCOUNT, iso(now)]
    if since is not None:
        filters.append("julianday(p.published_at) >= julianday(?)")
        params.append(iso(since))
    if post_id is not None:
        filters.append("p.id = ?")
        params.append(post_id)
    sql = f"""SELECT p.id, p.platform_post_id, p.published_at, p.title, p.distribution, p.permalink,
                s.source, s.observed_at, m.hook_skip_rate, m.reach, m.suginami_reach
            FROM posts p JOIN metric_snapshots s ON p.id=s.post_id
            JOIN instagram_reel_metrics m ON m.snapshot_id=s.id
            WHERE {' AND '.join(filters)} ORDER BY s.observed_at, s.id"""
    output = {}
    for item in db.execute(sql, params):
        row = dict(item)
        published, observed = time(row["published_at"]), time(row["observed_at"])
        if observed > now or (since and published < since):
            continue
        elapsed = observed - published
        hours = next((str(start) for start, end in WINDOWS.items()
                      if timedelta(hours=start) <= elapsed < timedelta(hours=end)), None)
        if hours is None:
            continue
        key = (row["id"], row["source"])
        evidence = output.setdefault(key, {
            "media_id": row["platform_post_id"], "source": row["source"], "published_at": iso(published),
            "title": row["title"], "permalink": row["permalink"], "distribution": row["distribution"],
            "weekday_jst": published.astimezone(JST).isoweekday(),
            "published_hour_jst": published.astimezone(JST).hour,
            "metrics": {metric: {} for metric in METRICS},
        })
        for metric in METRICS:
            value = metric_value(row, metric)
            current = evidence["metrics"][metric].get(hours)
            observed_at = iso(observed)
            if value is not None and (current is None or observed_at < current["observed_at"]):
                evidence["metrics"][metric][hours] = {"value": value, "observed_at": observed_at}
    return output


def baseline(db, now):
    rows = checkpoints(db, now, since=now - timedelta(days=60))
    sources = sorted({item["source"] for item in rows.values()})
    summary, cohorts = {}, {}
    for metric in METRICS:
        groups = {}
        for source in sources:
            observed = [item for item in rows.values() if item["source"] == source]
            h24 = sum("24" in item["metrics"][metric] for item in observed)
            h72 = sum("72" in item["metrics"][metric] for item in observed)
            paired = [item for item in observed if item["metrics"][metric].keys() == {"24", "72"}]
            paired.sort(key=lambda row: (row["published_at"], row["media_id"]), reverse=True)
            groups[source] = {"24h": h24, "72h": h72, "both": len(paired)}
            cohorts[metric, source] = [{key: value for key, value in item.items() if key != "metrics"}
                                       | {"checkpoints": item["metrics"][metric]} for item in paired[:LIMIT]]
        best = max(sources, key=lambda source: groups[source]["both"], default=None)
        summary[metric] = {"source": best, **groups.get(best, {"24h": 0, "72h": 0, "both": 0}), "by_source": groups}
    return summary, cohorts


def bind(db, plan_id, media_id, now, *, permalink=None):
    if bool(media_id) == bool(permalink) or (permalink and not reel_url(permalink)):
        raise ValueError("InstagramリールのメディアIDまたは公開URLを1つ指定してください")
    with transaction(db):
        plan = db.execute("""
            SELECT e.created_at FROM plans p JOIN experiments e ON e.id=p.experiment_id
            WHERE p.id=? AND e.account_username=?""", (plan_id, ACCOUNT)).fetchone()
        query = """SELECT id, published_at, platform_post_id, permalink FROM posts
                   WHERE account_username=? AND platform='instagram'"""
        if media_id:
            post = db.execute(query + " AND platform_post_id=?", (ACCOUNT, media_id)).fetchone()
        else:
            path = urlsplit(permalink).path.rstrip("/")
            matches = [row for row in db.execute(query, (ACCOUNT,))
                       if reel_url(row["permalink"]) and urlsplit(row["permalink"]).path.rstrip("/") == path]
            post = matches[0] if len(matches) == 1 else None
        if not plan or not post or not time(plan["created_at"]) <= time(post["published_at"]) <= now:
            raise ValueError("計画登録後の、D1で公開時刻を確認済みの対象リールのメディアIDを指定してください")
        previous = db.execute("SELECT plan_id, post_id FROM experiment_posts WHERE plan_id=? OR post_id=?",
                              (plan_id, post["id"])).fetchall()
        if previous:
            if len(previous) == 1 and tuple(previous[0]) == (plan_id, post["id"]):
                return post["platform_post_id"]
            raise ValueError("計画またはメディアIDが別の紐づけに使われています")
        db.execute("INSERT INTO experiment_posts VALUES (?, ?, ?)", (plan_id, post["id"], iso(now)))
        return post["platform_post_id"]


def comparison(plans, control, checkpoint, metric, threshold, expected=2):
    trial = [post["checkpoints"][checkpoint]["value"] for post in plans if checkpoint in post["checkpoints"]]
    if len(trial) != expected or len(control) < MINIMUM:
        return None
    reference = [post["checkpoints"][checkpoint]["value"] for post in control]
    previous = sum(reference) / len(reference)
    treatment = sum(trial) / len(trial)
    delta = treatment - previous
    directed = -delta if metric == "hook_skip_rate" else delta
    target = threshold if metric == "hook_skip_rate" else previous * threshold
    verdict = "no_clear_difference"
    if target > 0 and abs(directed) >= target:
        verdict = "favorable" if directed > 0 else "unfavorable"
    if metric != "hook_skip_rate" and previous == 0:
        verdict = "inconclusive"
    result = {"treatment": treatment, "baseline": previous, "difference": delta,
              "baselineCount": len(reference), "verdict": verdict}
    if expected == 1 and verdict != "inconclusive":
        result.update(verdict="observed", direction=verdict)
    return result


def evidence_for_experiment(db, experiment, data):
    sources = sorted({item["source"] for item in data.values()})
    metric = experiment["metric"]
    history = json.loads(experiment["baseline_json"])
    rows = db.execute("""
        SELECT p.*, social.published_at, social.permalink, social.platform_post_id, social.distribution,
               x.post_id FROM plans p LEFT JOIN experiment_posts x ON p.id=x.plan_id
        LEFT JOIN posts social ON social.id=x.post_id WHERE p.experiment_id=? ORDER BY p.slot
        """, (experiment["id"],))
    posts = []
    for row in rows:
        source = experiment["source"]
        measurements = data.get((row["post_id"], source))
        if not source or (not history and not measurements):
            candidates = [data[(row["post_id"], key)] for key in sources if (row["post_id"], key) in data]
            measurements = max(candidates, key=lambda item: len(item["metrics"][metric]), default=None)
        published = time(row["published_at"]) if row["published_at"] else None
        deadlines = {str(start): iso(published + timedelta(hours=end)) for start, end in WINDOWS.items()} if published else {}
        observed = measurements["metrics"][metric] if measurements else {}
        posts.append({
            "plan_id": row["id"], "topic_id": row["topic_id"], "title": row["title"],
            "media_id": row["platform_post_id"], "permalink": row["permalink"],
            "published_at": row["published_at"],
            "weekday_jst": published.astimezone(JST).isoweekday() if published else None,
            "published_hour_jst": published.astimezone(JST).hour if published else None,
            "distribution": row["distribution"], "deadlines": deadlines, "checkpoints": observed,
            "source": measurements["source"] if measurements else source,
        })
    return posts, history


def evaluate(db, now):
    with transaction(db):
        data = checkpoints(db, now)
        output = []
        for experiment in db.execute("SELECT * FROM experiments WHERE account_username=? ORDER BY cycle_date", (ACCOUNT,)):
            posts, history = evidence_for_experiment(db, experiment, data)
            daily = json.loads(experiment["policy_json"]).get("posts_per_experiment") == 1
            comparisons = {}
            for hours in map(str, WINDOWS):
                result = comparison(posts, history, hours, experiment["metric"], experiment["threshold"],
                                    expected=1 if daily else 2)
                if result is not None:
                    comparisons[hours] = result
            verdict = comparisons.get("24", {}).get("verdict", "inconclusive")
            reasons = []
            if len(history) < MINIMUM:
                reasons.append("事前登録した比較投稿が2本未満")
            if any(not post["media_id"] for post in posts):
                reasons.append("公開済み投稿IDの紐づけ待ち")
            if any("24" not in post["checkpoints"] for post in posts):
                reasons.append("指定された取得元・24時間窓の実測不足")
            if any("72" not in post["checkpoints"] for post in posts):
                reasons.append("指定された取得元・72時間窓の実測不足")
            if comparisons.get("24", {}).get("verdict") == "inconclusive":
                reasons.append("過去平均がゼロのため相対基準を判定できない")
            record = {"experiment_id": experiment["id"], "metric": experiment["metric"], "verdict": verdict,
                      "comparisons": comparisons, "posts": posts, "baseline": history, "reasons": reasons,
                      "uncertainty": DAILY_UNCERTAINTY if daily else UNCERTAINTY}
            payload = encode(record)
            db.execute("""
                INSERT INTO knowledge VALUES (?, ?, ?) ON CONFLICT (experiment_id) DO UPDATE SET
                evaluated_at=excluded.evaluated_at, result_json=excluded.result_json
                WHERE knowledge.result_json <> excluded.result_json
                """, (experiment["id"], iso(now), payload))
            output.append(record)
    return output

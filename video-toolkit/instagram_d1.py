"""Read Instagram observations from the existing Cloudflare D1 database."""
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ACCOUNT = "marumie_suginamikugikai"
METRICS = ("hook_skip_rate", "reach", "suginami_reach")


def reel_url(value):
    if not isinstance(value, str):
        return False
    parts = urlsplit(value)
    return (parts.scheme == "https" and parts.netloc in {"www.instagram.com", "instagram.com"}
            and re.fullmatch(r"/reel/[A-Za-z0-9_-]+/?", parts.path) is not None)


class D1:
    def __init__(self, args):
        self.api = args.d1_api
        self.database = args.wrangler_database
        self.config = args.wrangler_config
        if self.api:
            keys = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_D1_DATABASE_ID")
            missing = [key for key in keys if not os.environ.get(key)]
            if missing:
                raise ValueError("Cloud環境に未設定: " + ", ".join(missing))
            self.token, account, database = (os.environ[key] for key in keys)
            if not all(re.fullmatch(r"[a-fA-F0-9-]{16,64}", value) for value in (account, database)):
                raise ValueError("CloudflareのアカウントIDとD1データベースIDを確認してください")
            self.endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account}/d1/database/{database}/query"

    def query(self, sql):
        if self.api:
            request = Request(self.endpoint, data=json.dumps({"sql": sql}).encode(), headers={
                "Authorization": "Bearer " + self.token, "Content-Type": "application/json",
            })
            try:
                with urlopen(request, timeout=45) as response:
                    payload = json.load(response)
            except HTTPError as error:
                raise ValueError(f"D1 REST APIが HTTP {error.code} を返しました") from None
            if not payload.get("success"):
                raise ValueError("D1 APIがクエリを受け付けませんでした。DB ID、読み取り権限、列設定を確認してください")
            result = payload["result"]
        else:
            cmd = ["wrangler", "d1", "execute", self.database, "--remote", "--json", "--command", sql]
            if self.config:
                cmd.extend(("--config", str(self.config)))
            process = subprocess.run(cmd, text=True, capture_output=True, check=False)
            if process.returncode:
                raise ValueError("WranglerでD1を読み取れませんでした。既存の認証、D1名、設定ファイルを確認してください")
            result = json.loads(process.stdout)
        if len(result) != 1 or not result[0].get("success"):
            raise ValueError("D1から正常な読み取り結果が返りませんでした")
        return result[0]["results"]


def identifier(name):
    return '"' + name.replace('"', '""') + '"'


def schema(client):
    tables = client.query("SELECT name FROM sqlite_schema WHERE type IN ('table', 'view') ORDER BY name")
    return {row["name"]: [column["name"] for column in client.query(f'PRAGMA table_info({identifier(row["name"])})')]
            for row in tables if not row["name"].startswith(("_cf_", "sqlite_"))}


def column(columns, *names, required=True):
    for name in names:
        if name in columns:
            return name
    if required:
        raise ValueError(f"D1列が見つかりません: {' / '.join(names)}。d1-schema と --d1-query を使ってください")
    return None


def field(alias, name):
    return f"{alias}.{identifier(name)}" if name else "NULL"


def worker_query():
    """Read the existing Worker tables using the Graph media ID and publication time."""
    return f"""
        SELECT a.username AS account_username, CAST(c.media_id AS TEXT) AS media_id,
               c.published_at, COALESCE(c.permalink, p.permalink) AS permalink,
               COALESCE(c.caption, p.caption) AS title, s.observed_at, s.source,
               r.reels_skip_rate AS hook_skip_rate, s.reach, NULL AS suginami_reach,
               NULL AS distribution
        FROM instagram_content c
        JOIN accounts a ON a.id = c.account_id
        LEFT JOIN instagram_media im ON im.media_id = c.media_id
        LEFT JOIN posts p ON p.id = im.post_id AND p.account_id = c.account_id
        LEFT JOIN metric_snapshots s ON s.post_id = p.id
        LEFT JOIN instagram_reel_metrics r ON r.post_id = s.post_id
             AND r.observed_at = s.observed_at AND r.source = s.source
        WHERE LOWER(LTRIM(a.username, '@')) = '{ACCOUNT}' AND c.product_type = 'REELS'
              AND c.published_at IS NOT NULL
        """


def default_query(tables):
    """Select the existing Worker schema or the wide snapshot schema."""
    worker_columns = {
        "accounts": {"id", "username"},
        "instagram_content": {"account_id", "media_id", "published_at", "product_type", "permalink", "caption"},
        "instagram_media": {"media_id", "post_id"},
        "posts": {"id", "account_id", "permalink", "caption"},
        "metric_snapshots": {"post_id", "observed_at", "source", "reach"},
        "instagram_reel_metrics": {"post_id", "observed_at", "source", "reels_skip_rate"},
    }
    if all(columns.issubset(tables.get(table, ())) for table, columns in worker_columns.items()):
        return worker_query()
    try:
        posts, snapshots, metrics = (tables[name] for name in ("posts", "metric_snapshots", "instagram_reel_metrics"))
    except KeyError:
        raise ValueError("既定のD1テーブルが見つかりません。d1-schema と --d1-query を使ってください") from None

    username = column(posts, "account_username", "instagram_username", "username", "account_handle")
    post_id = column(posts, "platform_post_id", "media_id", "instagram_media_id", "external_id")
    published = column(posts, "published_at", "posted_at", "media_timestamp")
    observed = column(snapshots, "observed_at", "snapshot_at", "collected_at", "captured_at")
    source = column(snapshots, "source", "source_name", "state_source")
    snapshot_id = column(snapshots, "id", "snapshot_id")
    snapshot_post = column(snapshots, "post_id")
    metrics_snapshot = column(metrics, "snapshot_id", "metric_snapshot_id")
    published_source = column(posts, "published_at_source", required=False)
    platform = column(posts, "platform", required=False)
    surface = column(posts, "media_product_type", "product_type", required=False)
    filters = [f"LOWER(LTRIM({field('p', username)}, '@')) = '{ACCOUNT}'"]
    if published_source:
        filters.append(f"""LOWER({field("p", published_source)}) IN
        ('instagram', 'instagram_api', 'instagram_graph_api', 'instagram_graph', 'meta_graph_api', 'graph_api',
         'instagram_media_timestamp', 'meta', 'vidiq', 'vidiq_mcp')""")
    if platform:
        filters.append(f"LOWER({field('p', platform)}) = 'instagram'")
    if surface:
        filters.append(f"LOWER({field('p', surface)}) IN ('reel', 'reels')")
    choices = {
        "source": field("s", source), "observed_at": field("s", observed),
        "media_id": f"CAST({field('p', post_id)} AS TEXT)", "published_at": field("p", published),
        "account_username": field("p", username),
        "permalink": field("p", column(posts, "permalink", "url", required=False)),
        "title": field("p", column(posts, "title", "caption", required=False)),
        "distribution": field("p", column(posts, "distribution", "distribution_type", required=False)),
        "hook_skip_rate": field("m", column(metrics, "hook_skip_rate", "skip_rate_3s", required=False)),
        "reach": field("m", column(metrics, "reach", "accounts_reached", required=False)),
        "suginami_reach": field("m", column(metrics, "suginami_reach", required=False)),
    }
    select = ", ".join(f"{value} AS {key}" for key, value in choices.items())
    join = "LEFT JOIN" if surface else "JOIN"
    return f"""SELECT {select}
        FROM posts p {join} metric_snapshots s ON {field('p', column(posts, 'id'))} = {field('s', snapshot_post)}
        {join} instagram_reel_metrics m ON {field('s', snapshot_id)} = {field('m', metrics_snapshot)}
        WHERE {' AND '.join(filters)}"""


def observations(client, query_file: Path | None = None):
    query = query_file.read_text(encoding="utf-8") if query_file else default_query(schema(client))
    query = query.strip().removesuffix(";")
    if ";" in query or not re.match(r"(?is)^(SELECT|WITH)\b", query):
        raise ValueError("--d1-query には対象アカウントのInstagramリールを返す単一SELECTを指定してください")
    offset, size = 0, 500
    while True:
        page = client.query(f"""SELECT * FROM ({query}) AS reel_observations
            WHERE LOWER(LTRIM(account_username, '@')) = '{ACCOUNT}'
            ORDER BY observed_at, CAST(media_id AS TEXT), source LIMIT {size} OFFSET {offset}""")
        yield from page
        if len(page) < size:
            break
        offset += len(page)

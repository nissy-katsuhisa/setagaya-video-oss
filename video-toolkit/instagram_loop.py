"""Operate the Suginami Instagram reel improvement loop from Codex Cloud."""
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from urllib.error import URLError

from instagram_d1 import D1, observations, schema
from instagram_ledger import baseline, bind, evaluate, ledger, sync
from instagram_planning import InvalidHypothesis, TopicsUnavailable, instructions, read_json, register
from instagram_production import render, review, sha256, write_json
from instagram_sites import export_sites

LOCAL = Path("local")
PUBLISHING = LOCAL / "publishing"
DATABASE = PUBLISHING / "social.sqlite3"
PRODUCTION = PUBLISHING / "experiments"
REFERENCES = LOCAL / "reel-analysis"
TOPICS = PUBLISHING / "suginami-topics.json"
RECEIPTS = PUBLISHING / "instagram-publications"


def d1_options(parser, *, required=False):
    method = parser.add_mutually_exclusive_group(required=required)
    method.add_argument("--d1-api", action="store_true", help="Cloudflare D1の読み取りREST API")
    method.add_argument("--wrangler-database", metavar="NAME", help="既存のWrangler D1名またはbinding")
    parser.add_argument("--wrangler-config", type=Path)
    parser.add_argument("--d1-query", type=Path, help="本番スキーマを標準列に変換する読み取りSQL")


def planning_options(parser):
    parser.add_argument("--topics", type=Path, default=TOPICS)
    parser.add_argument("--references", type=Path, default=REFERENCES)
    parser.add_argument("--anchor", type=date.fromisoformat, help="初回サイクルの起点の日付（JST）")


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--db", type=Path, default=DATABASE)
    commands = cli.add_subparsers(dest="command", required=True)
    d1_options(commands.add_parser("d1-schema", help="テーブル・列名だけを表示"), required=True)
    d1_options(commands.add_parser("sync", help="既存D1から実測を取り込む"), required=True)
    d1_options(commands.add_parser("baseline", help="KPI別に60日間の両窓の実測数を確認"))

    planning_options(commands.add_parser("plan", help="JSTの2日周期で仮説と2本を事前登録"))
    cycle = commands.add_parser("cycle", help="同期、公開IDの紐づけ、評価、当日分の企画")
    d1_options(cycle, required=True)
    planning_options(cycle)
    cycle.add_argument("--receipts", type=Path, default=RECEIPTS)
    cycle.add_argument("--site-checkout", type=Path, help="評価後に既存Sitesのグリッド用JSONも更新")
    packet = commands.add_parser("instructions", help="2本分の制作指示を書き出す")
    packet.add_argument("experiment_id")
    packet.add_argument("--production-root", type=Path, default=PRODUCTION)
    video = commands.add_parser("render", help="字幕変更を焼き付け、独立審査へ渡す")
    video.add_argument("plan_id")
    video.add_argument("input", type=Path, help="公式録画を照合済みの制作プラン")
    video.add_argument("--producer", required=True)
    video.add_argument("--font", type=Path)
    video.add_argument("--production-root", type=Path, default=PRODUCTION)
    checked = commands.add_parser("review", help="独立審査の結果を制作物の版とともに記録")
    checked.add_argument("plan_id")
    checked.add_argument("report", type=Path)
    checked.add_argument("--production-root", type=Path, default=PRODUCTION)
    linking = commands.add_parser("bind", help="確認済みのInstagramメディアIDを計画に紐づける")
    linking.add_argument("plan_id")
    linking.add_argument("media_id", nargs="?")
    linking.add_argument("--permalink")
    commands.add_parser("evaluate", help="公開後の実測と根拠を台帳に記録")
    sites = commands.add_parser("export-sites", help="既存のSitesに渡す検証グリッドのJSONを更新")
    sites.add_argument("site_checkout", type=Path)
    state = commands.add_parser("state", help="次回のCloudタスクで同じファイルを開けるか確認するための一覧")
    state.add_argument("--topics", type=Path, default=TOPICS)
    state.add_argument("--references", type=Path, default=REFERENCES)
    state.add_argument("--production-root", type=Path, default=PRODUCTION)
    state.add_argument("--include", type=Path, action="append", default=[], help="追加で照合する設定・素材のファイル")
    return cli


def state_report(args):
    if not args.db.is_file():
        raise ValueError("既存の台帳を開けません。Cloudの永続化設定を確認してください")
    from contextlib import closing

    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        counts = {name: db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                  for name in ("posts", "metric_snapshots", "experiments", "plans", "experiment_posts", "knowledge")}
        fingerprint = hashlib.sha256()
        for statement in db.iterdump():
            fingerprint.update((statement + "\n").encode())
    return {"database": str(args.db.resolve()), "counts": counts, "ledger_sha256": fingerprint.hexdigest(),
            "additional_sha256": {str(path): sha256(path) for path in args.include},
            "topics_sha256": sha256(args.topics) if args.topics.is_file() else None,
            "reference_sha256": {str(path.relative_to(args.references)): sha256(path)
                                 for path in sorted(args.references.glob("*/analysis.json"))},
            "production_sha256": {str(path.relative_to(args.production_root)): sha256(path)
                                  for path in sorted(args.production_root.glob("*/*"))
                                  if path.is_file() and path.suffix in {".json", ".mp4"}},
            "d1_environment": {key: bool(os.environ.get(key)) for key in
                               ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_D1_DATABASE_ID")}}


def sync_from_d1(db, args):
    return sync(db, observations(D1(args), args.d1_query))


def run(db, args, now):
    command = args.command
    if command == "sync":
        return sync_from_d1(db, args)
    if command == "baseline":
        result = {"lookback_days": 60}
        if args.d1_api or args.wrangler_database:
            result["sync"] = sync_from_d1(db, args)
        result["metrics"] = baseline(db, now)[0]
        return result
    if command == "plan":
        return register(db, now, args.topics, args.references, args.anchor)
    if command == "cycle":
        synced = sync_from_d1(db, args)
        pending = []
        for receipt in sorted(args.receipts.glob("*.json")):
            row = read_json(receipt)
            try:
                bind(db, row["plan_id"], row.get("media_id"), now, permalink=row.get("permalink"))
            except ValueError as error:
                pending.append({"receipt": receipt.name, "reason": str(error)})
        outcomes = evaluate(db, now)
        result = {"sync": synced, "publication_receipts_pending": pending, "evaluated": len(outcomes)}
        try:
            result["planning"] = register(db, now, args.topics, args.references, args.anchor,
                                          proposal=getattr(args, "hypothesis", None),
                                          require_proposal=getattr(args, "require_hypothesis", False),
                                          publishing=getattr(args, "content_root", None),
                                          daily=getattr(args, "daily", False),
                                          occupied_dates=getattr(args, "occupied_dates", ()))
        except TopicsUnavailable as error:
            result["planning"] = {"status": "waiting_for_topics", "reason": str(error)}
        except InvalidHypothesis as error:
            result["planning"] = {"status": "invalid_hypothesis", "reason": str(error)}
        result["open_plans"] = [dict(row) for row in db.execute(
            "SELECT id, experiment_id, status FROM plans WHERE status IN ('production', 'review') ORDER BY planned_date")]
        if args.site_checkout:
            result["sites"] = export_sites(db, args.site_checkout)
        return result
    if command == "instructions":
        packets = instructions(db, args.experiment_id)
        for packet in packets:
            write_json(args.production_root / packet["plan_id"] / "production.json", packet)
        return packets
    if command == "render":
        if not args.producer.strip():
            raise ValueError("制作者の識別子を指定してください")
        return render(db, args.plan_id, args.input, args.production_root, args.producer.strip(), args.font)
    if command == "review":
        return review(db, args.plan_id, args.production_root, read_json(args.report))
    if command == "bind":
        media_id = bind(db, args.plan_id, args.media_id, now, permalink=args.permalink)
        return {"plan_id": args.plan_id, "media_id": media_id}
    if command == "evaluate":
        return evaluate(db, now)
    if command == "export-sites":
        return export_sites(db, args.site_checkout)
    raise ValueError("サポートされていない処理です")


def main():
    cli = parser()
    args = cli.parse_args()
    try:
        if args.command == "d1-schema":
            output = schema(D1(args))
        elif args.command == "state":
            output = state_report(args)
        else:
            # Validate auth before creating a new local ledger for a remote operation.
            if getattr(args, "d1_api", False):
                D1(args)
            with ledger(args.db) as db:
                output = run(db, args, datetime.now(timezone.utc))
        print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, URLError, subprocess.SubprocessError) as error:
        cli.exit(1, f"Instagram改善ループを続けられません。{error}\n")


if __name__ == "__main__":
    main()

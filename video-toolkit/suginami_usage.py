"""Allowlisted Claude Code result counters. CLI estimates are not invoices."""
import hashlib
import json
import math

COUNTERS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
TOOLS = ("web_search_requests", "web_fetch_requests")


def count(value):
    return value if type(value) is int and 0 <= value < 10**12 else None


def amount(value):
    if type(value) in (int, float) and 0 <= value < 10**6 and math.isfinite(value):
        return value


def usage_record(result, cloud_api):
    usage = result.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    tools = usage.get("server_tool_use")
    tools = tools if isinstance(tools, dict) else {}
    return {
        "route": "direct_api" if cloud_api else "cli_unverified",
        "cli_estimate_usd": amount(result.get("total_cost_usd")),
        "tool_cost_usd": None,
        **{key: count(usage.get(key)) for key in COUNTERS},
        **{key: count(tools.get(key)) for key in TOOLS},
    }


def cost_line(store, manifest, plan):
    from instagram_cloud import HEX, PLAN
    from suginami_opus import OPUS

    unknown = "Claude API利用額 不明（記録不足）"
    try:
        if not PLAN.fullmatch(plan):
            return unknown
        info = manifest["files"][f"editorial/{plan}/v2/opus-model-provenance.json"]
        digest = info["sha256"]
        if not HEX.fullmatch(digest) or info["chunks"] != [digest] or not 0 < info["size"] <= 65536:
            return unknown
        data = store.blob(digest)
        if len(data) != info["size"] or hashlib.sha256(data).hexdigest() != digest:
            return unknown
        meta = json.loads(data)
        if meta.get("actual_models") != [OPUS] or meta.get("completed") is not True:
            return unknown
        usage = meta.get("usage_record", {})
        estimate = amount(usage.get("cli_estimate_usd"))
        direct = meta.get("execution") == "cloud-anthropic-api"
        if direct and usage.get("route") == "direct_api" and estimate is not None:
            price = f"概算 USD {estimate:.6f}（CLI集計）"
        elif direct:
            price = "不明（直接API）"
        else:
            price = "不明（Claude Codeの契約・API区分未確認）"
        values = [count(usage.get(k)) for k in COUNTERS + TOOLS]
        numbers = [str(v) if v is not None else "不明" for v in values]
        return (f"Claude API利用額 {price}｜{OPUS} 制作分\n"
                f"入力/出力 {numbers[0]}/{numbers[1]}・キャッシュ作成/読取 {numbers[2]}/{numbers[3]} tokens\n"
                f"検索/取得 {numbers[4]}/{numbers[5]} 回・ツール料金内訳 不明")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return unknown

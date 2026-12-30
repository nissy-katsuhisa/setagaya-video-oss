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
    models = result.get("modelUsage")
    models = models if isinstance(models, dict) else {}
    amounts = [amount(row.get("costUSD")) for row in models.values() if isinstance(row, dict)]
    costs = [n for n in amounts if n is not None]
    partial = math.fsum(costs) if costs and amount(result.get("total_cost_usd")) is None else None
    return {
        "model_count": len(models) or None,
        "partial_usd": partial,
        "route": "direct_api" if cloud_api else "cli_unverified",
        "cli_estimate_usd": amount(result.get("total_cost_usd")),
        "tool_cost_usd": None,
        **{key: count(usage.get(key)) for key in COUNTERS},
        **{key: count(tools.get(key)) for key in TOOLS},
    }


def completed_cost(store, manifest, plan):
    from instagram_cloud import HEX, PLAN
    from suginami_opus import OPUS
    from suginami_reel_v2 import ASTRA_PROVENANCE, OPUS_PROVENANCE, astra_authorship

    unknown = "Claude API利用額 不明（記録不足）"
    try:
        if not PLAN.fullmatch(plan):
            return unknown
        prefix = f"editorial/{plan}/v2/"
        files = manifest["files"]
        astra = prefix + ASTRA_PROVENANCE in files
        info = files[prefix + (ASTRA_PROVENANCE if astra else OPUS_PROVENANCE)]
        digest = info["sha256"]
        if not HEX.fullmatch(digest) or info["chunks"] != [digest] or not 0 < info["size"] <= 65536:
            return unknown
        data = store.blob(digest)
        if len(data) != info["size"] or hashlib.sha256(data).hexdigest() != digest:
            return unknown
        meta = json.loads(data)
        if astra:
            if prefix + OPUS_PROVENANCE not in files and astra_authorship(meta, plan):
                return "制作モデル GPT-6.3 Astra（Codex）｜Claude直接API未使用"
            return unknown
        if meta.get("actual_models") != [OPUS] or meta.get("completed") is not True:
            return unknown
        usage = meta.get("usage_record", {})
        estimate = amount(usage.get("cli_estimate_usd"))
        direct = meta.get("execution") == "cloud-anthropic-api"
        if direct and usage.get("route") == "direct_api" and estimate is not None:
            price = f"概算 USD {estimate:.6f}（CLI集計）"
        elif direct and usage.get("route") == "direct_api" and amount(usage.get("partial_usd")) is not None:
            price = f"既知小計（概算）USD {usage['partial_usd']:.6f}・全額不明"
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


def recover_usage(output):
    """Inspect only billing fields. This must never turn a broken stream into success."""
    if isinstance(output, bytes):
        output = output.decode("utf-8", "replace")
    latest = {}
    for line in (output or "").split("\n"):
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            # CLI totals are cumulative within one invocation, not additive.
            if (amount(event.get("total_cost_usd")) is not None or not latest
                    or (event.get("modelUsage") and amount(latest.get("total_cost_usd")) is None)):
                latest = event
    return usage_record(latest, True)


def failed_cost(records):
    """Count a CLI invocation once, including when a receipt is also in diagnostics."""
    seen = {}
    for item in records:
        key = item["execution_id"]
        usage = item.get("usage_record") or {}
        if usage.get("route") != "direct_api":
            usage = {}
        estimate = amount(usage.get("cli_estimate_usd"))
        if estimate is None:
            estimate = amount(usage.get("partial_usd"))
        if key in seen and seen[key] != estimate:
            estimate = None
        seen[key] = estimate
    known = [v for v in seen.values() if v is not None]
    subtotal = f"既知小計（概算）USD {math.fsum(known):.6f}" if known else "既知額なし"
    return f"Claude API 失敗分 {len(seen)}実行・{subtotal}・全額不明（ツール内訳未確認）"


def failed_history(store, manifest, plan):
    from instagram_cloud import HEX

    prefix = f"editorial/{plan}/v2/failed-usage/"
    records = []
    for key, info in manifest["files"].items():
        if not key.startswith(prefix):
            continue
        digest = info["sha256"]
        if (not HEX.fullmatch(digest) or info["chunks"] != [digest]
                or not 0 < info["size"] <= 65536 or len(records) >= 32):
            raise ValueError
        raw = store.blob(digest)
        if len(raw) != info["size"] or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError
        receipt = json.loads(raw)
        if (not isinstance(receipt, dict) or receipt["plan_id"] != plan
                or key != prefix + receipt["execution_id"] + ".json"):
            raise ValueError
        records.append(receipt)
    return records


def cost_line(store, manifest, plan):
    from instagram_cloud import PLAN

    line = completed_cost(store, manifest, plan)
    if not PLAN.fullmatch(plan):
        return line
    try:
        records = failed_history(store, manifest, plan)
        return line + ("\n" + failed_cost(records) if records else "")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return line + "\nClaude API 失敗分 照合不能・全額不明"

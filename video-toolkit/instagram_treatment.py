"""Validate experiment changes that the renderer or editor can apply to both reels."""
import re


CAPTION_COLORS = {"white": "#ffffff", "yellow": "#ffe45c", "cyan": "#92edff"}
CAPTION_NAMES = {
    "hook_caption_scale": "冒頭字幕サイズ", "body_caption_scale": "本文字幕サイズ",
    "hook_caption_color": "冒頭字幕の色", "body_caption_color": "本文字幕の色",
    "hook_caption_position": "冒頭字幕の位置", "body_caption_position": "本文字幕の位置",
}
CAPTION_DEFAULTS = {"scale": 100, "color": "white", "position": "bottom"}
SCRIPT_FIELDS = {
    "hook": ("title", "caption", "narration", "motif"),
    "question": ("title", "caption", "narration", "diagram"),
    "explanation": ("title", "caption", "narration", "diagram"),
    "answer": ("title", "caption", "narration", "diagram"),
}


def valid_caption_style(key, value):
    if key not in CAPTION_NAMES:
        return False
    setting = key.rsplit("_", 1)[1]
    if setting == "scale":
        return type(value) is int and 90 <= value <= 125
    options = CAPTION_COLORS if setting == "color" else ("top", "bottom")
    return isinstance(value, str) and value in options


def caption_value(key, text):
    value = text
    if key.endswith("_scale") and re.fullmatch(r"[0-9]{2,3}%", text):
        value = int(text[:-1])
    if not valid_caption_style(key, value):
        raise ValueError("字幕の変更値は 90～125%、white/yellow/cyan、top/bottom の対応値を指定してください")
    return value


def proposal_text(record, key, max_length):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise ValueError(f"仮説提案に {key} を記録してください")
    return value.strip()


def proposed_change(record):
    if not isinstance(record, dict):
        raise ValueError("仮説提案の change はJSONオブジェクトで記録してください")
    change = {key: proposal_text(record, key, 240 if key in ("from", "to") else 60)
              for key in ("kind", "variable", "label", "from", "to")}
    kind, variable = change["kind"], change["variable"]
    if not re.fullmatch(r"[a-z][a-z0-9_]*", variable) or change["from"] == change["to"]:
        raise ValueError("変更点の識別子と異なる変更前・変更後を記録してください")
    if kind == "caption":
        before = caption_value(variable, change["from"])
        after = caption_value(variable, change["to"])
        if before != CAPTION_DEFAULTS[variable.rsplit("_", 1)[1]] or before == after:
            raise ValueError("字幕は標準設定からの具体的な変更を一つ指定してください")
    elif kind == "script" and variable not in CAPTION_NAMES:
        scene, field = (proposal_text(record, key, 30) for key in ("scene", "field"))
        if field not in SCRIPT_FIELDS.get(scene, ()):
            raise ValueError("制作時に確認できる場面と台本項目を一つ指定してください")
        change.update(scene=scene, field=field, instruction=proposal_text(record, "instruction", 800))
    else:
        raise ValueError("change.kind は caption または script を指定してください")
    return change


def script_evidence(plan, change):
    field = change["field"]
    evidence = []
    for index, scene in enumerate(plan["scenes"]):
        if scene["kind"] != change["scene"]:
            continue
        if field == "caption":
            value = [row["text"] for row in scene.get("subtitles", [])]
        elif field == "narration":
            value = scene.get("narration_text")
        else:
            value = scene.get(field)
        if not value:
            raise ValueError("実験で指定された場面に台本上の変更を記録してください")
        evidence.append({"scene_index": index, "value": value})
    if not evidence:
        raise ValueError("実験で指定された場面が制作プランにありません")
    return {"scene": change["scene"], "field": field, "applied": evidence}

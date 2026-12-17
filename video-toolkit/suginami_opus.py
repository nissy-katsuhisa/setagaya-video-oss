"""Run an existing Claude Code login and record the model used for a V2 scene."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
from tempfile import TemporaryDirectory


OPUS = "claude-opus-5-5"


def run(package):
    brief = (package / "opus-brief.md").read_text(encoding="utf-8")
    if not brief.strip():
        raise ValueError("Opusに渡す制作指示が空です")
    claude = shutil.which("claude")
    if not claude:
        raise ValueError("既存のClaude CodeをPATHから確認できません")
    env = os.environ.copy()
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "SUGINAMI_SITES_SERVICE_TOKEN",
                "CLOUDFLARE_API_TOKEN", "INSTAGRAM_PUBLISH_ACCESS_TOKEN"):
        env.pop(key, None)
    command = [
        claude, "-p", "--model", OPUS, "--output-format", "stream-json", "--verbose",
        "--safe-mode", "--no-session-persistence", "--no-chrome", "--strict-mcp-config",
        "--disable-slash-commands", "--permission-mode", "acceptEdits",
        "--tools", "Read,Write,Edit,Glob,Grep", "--allowedTools", "Read", "Write", "Edit", "Glob", "Grep",
    ]
    result = subprocess.run(command, cwd=package, input=brief, env=env,
                            capture_output=True, text=True, timeout=1800)
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    requested = next((event.get("model") for event in events
                      if event.get("type") == "system" and event.get("subtype") == "init"), None)
    assistant = {event.get("message", {}).get("model") for event in events if event.get("type") == "assistant"}
    actual = sorted(model for model in assistant if model and model != "<synthetic>")
    completion = next((event for event in reversed(events) if event.get("type") == "result"), {})
    finished = bool(result.returncode == 0 and requested == OPUS and actual == [OPUS]
                    and completion.get("subtype") == "success" and completion.get("is_error") is False)
    runtime = platform.system()
    if runtime == "Linux" and "microsoft" in platform.release().lower():
        runtime = "Windows (WSL)"
    summary = {"requested_model": OPUS, "initialized_model": requested,
               "actual_models": actual, "runtime": runtime, "completed": finished}
    with TemporaryDirectory(dir=package) as folder:
        staged = Path(folder) / "opus-model-provenance.json"
        staged.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staged.replace(package / staged.name)
    if not finished:
        raise ValueError("Claude Opus 5.5 の正常終了と実応答モデルを確認できません")
    return summary


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("package", type=Path)
    args = cli.parse_args()
    try:
        print(json.dumps(run(args.package.resolve()), ensure_ascii=False))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        cli.exit(1, f"V2のOpus制作を続けられません。{type(error).__name__}\n")

"""Run Claude Code and record the model used for a V2 scene."""
from argparse import ArgumentParser
from suginami_usage import usage_record, recover_usage
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
from tempfile import TemporaryDirectory


OPUS = "claude-opus-5-5"


def cloud_executable():
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        raise ValueError("Cloud Secrets の ANTHROPIC_API_KEY が未設定です")
    claude = shutil.which("claude")
    if not claude:
        raise ValueError("CloudにClaude Codeが見つかりません")
    return claude


def run(package, *, cloud_api=False, diagnostics=None):
    # Only fixed labels and numeric process status may leave the isolated runner.
    diag = diagnostics if diagnostics is not None else {}
    diag.update(stage="brief", returncode=None)
    brief = (package / "opus-brief.md").read_text(encoding="utf-8")
    if not brief.strip():
        raise ValueError("Opusに渡す制作指示が空です")
    diag["stage"] = "executable"
    claude = cloud_executable() if cloud_api else shutil.which("claude")
    if not claude:
        raise ValueError("既存のClaude CodeをPATHから確認できません")
    diag["stage"] = "cli"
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
    if cloud_api:
        # Use the configured Anthropic key, excluding other provider credentials
        # and inherited Claude login, plugins, or provider settings.
        allowed = {"PATH", "LANG", "LC_ALL", "TMPDIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
                   "http_proxy", "https_proxy", "no_proxy", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE",
                   "SSL_CERT_DIR", "ANTHROPIC_API_KEY"}
        env = {key: value for key, value in env.items() if key in allowed}
        command += ["--bare"]
        with TemporaryDirectory(prefix="claude-home-", dir=package.parent) as isolated:
            env["HOME"] = isolated
            result = subprocess.run(command, cwd=package, input=brief, env=env,
                                    capture_output=True, text=True, timeout=1800)
    else:
        result = subprocess.run(command, cwd=package, input=brief, env=env,
                                capture_output=True, text=True, timeout=1800)
    diag.update(stage="stream_json", returncode=result.returncode)
    if cloud_api:
        diag["usage_record"] = recover_usage(result.stdout)
    events = []
    # Text-mode subprocess normalizes CRLF. Unicode separators are valid JSON string data.
    for line in result.stdout.split("\n"):
        if line.startswith("{"):
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError("invalid event")
            if event.get("type") == "assistant" and (not isinstance(event.get("message", {}), dict)
                    or not isinstance(event.get("message", {}).get("model"), (str, type(None)))):
                raise ValueError("invalid model")
            events.append(event)
    diag["stage"] = "verify_response"
    requested = next((event.get("model") for event in events
                      if event.get("type") == "system" and event.get("subtype") == "init"), None)
    assistant = {event.get("message", {}).get("model") for event in events if event.get("type") == "assistant"}
    actual = sorted(model for model in assistant if model and model != "<synthetic>")
    completion = next((event for event in reversed(events) if event.get("type") == "result"), {})
    billing = diag["usage_record"] if cloud_api else usage_record(completion, False)
    diag["usage_record"] = billing
    finished = bool(result.returncode == 0 and requested == OPUS and actual == [OPUS]
                    and completion.get("subtype") == "success" and completion.get("is_error") is False)
    if not finished:
        # No free text, server-provided strings, prompt, stderr, or credential material.
        kinds = ("authentication_error", "permission_error", "rate_limit_error", "billing_error",
                 "overloaded_error", "api_error", "invalid_request_error")
        errors = [item.get("error") for item in events]
        types = [item.get("type") if isinstance(item, dict) else item for item in errors]
        reason = next((kind for kind in kinds if kind in types), None)
        if reason is None:
            if result.returncode:
                reason = "cli_nonzero"
            elif not completion:
                reason = "missing_result"
            elif completion.get("subtype") != "success" or completion.get("is_error") is not False:
                reason = "result_error"
            elif requested != OPUS:
                reason = "init_mismatch"
            else:
                reason = "model_mismatch" if actual else "missing_model"
        diag["reason"] = reason
    diag["stage"] = "write_provenance"
    runtime = platform.system()
    if runtime == "Linux" and "microsoft" in platform.release().lower():
        runtime = "Windows (WSL)"
    summary = {"requested_model": OPUS, "initialized_model": requested,
               "actual_models": actual, "runtime": runtime, "completed": finished, "usage_record": billing}
    if cloud_api:
        summary["execution"] = "cloud-anthropic-api"
    with TemporaryDirectory(dir=package) as folder:
        staged = Path(folder) / "opus-model-provenance.json"
        staged.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staged.replace(package / staged.name)
    if not finished:
        diag["stage"] = "verify_response"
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

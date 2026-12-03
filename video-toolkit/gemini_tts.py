"""Write a Japanese narration track using the Gemini audio API."""
import argparse
from base64 import b64decode
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

API = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-3.8-flash-tts"
DEFAULT_VOICE = "Leda"


def api_key():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        key_path = Path.home() / ".config" / "gemini" / "api_key"
        if key_path.is_file():
            key = key_path.read_text(encoding="utf-8").strip()
    if not key:
        raise ValueError("GEMINI_API_KEY または ~/.config/gemini/api_key を設定してください")
    return key


def request_audio(text, model, voice):
    request = Request(
        f"{API}/models/{model}:generateContent",
        headers={"x-goog-api-key": api_key(), "Content-Type": "application/json"},
        data=json.dumps({
            "contents": [{"parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
            },
        }, ensure_ascii=False).encode("utf-8"),
    )
    context = ssl.create_default_context()
    mac_certs = Path("/etc/ssl/cert.pem")
    if not context.get_ca_certs() and mac_certs.is_file():
        context.load_verify_locations(cafile=str(mac_certs))
    try:
        with urlopen(request, timeout=180, context=context) as response:
            payload = json.load(response)
    except HTTPError as error:
        raise ValueError(f"Gemini TTSがHTTP {error.code}を返しました（モデル {model}）") from None
    except (URLError, TimeoutError):
        raise ValueError("Gemini TTSへの接続を確認してください") from None
    for candidate in payload.get("candidates", []):
        for part in candidate.get("content", {}).get("parts", []):
            audio = part.get("inlineData", {})
            mime = audio.get("mimeType", "").lower()
            if not audio.get("data"):
                continue
            raw = b64decode(audio["data"], validate=True)
            if mime.startswith(("audio/wav", "audio/x-wav")) and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
                return raw, ["-f", "wav"]
            if mime.startswith(("audio/l16", "audio/pcm")):
                rate = re.search(r"\brate\s*=\s*(\d+)\b", mime)
                if raw and len(raw) % 2 == 0:
                    return raw, ["-f", "s16le", "-ar", rate[1] if rate else "24000", "-ac", "1"]
    raise ValueError("Gemini TTSの応答にWAVまたはPCM音声がありません")


def render(text, output, *, model, voice, tempo):
    raw, input_format = request_audio(text, model, voice)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        wave = Path(temporary) / "narration.wav"
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", *input_format, "-i", "pipe:0",
            "-af", f"atempo={tempo:g},loudnorm=I=-17:TP=-2:LRA=7",
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(wave),
        ], input=raw, check=True)
        wave.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default=os.environ.get("GEMINI_TTS_MODEL") or DEFAULT_MODEL)
    parser.add_argument("--voice", default=os.environ.get("GEMINI_TTS_VOICE") or DEFAULT_VOICE)
    parser.add_argument("--tempo", type=float, default=1.0)
    args = parser.parse_args()
    model = args.model.removeprefix("models/")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model):
        parser.error("Gemini TTSモデル名を指定してください")
    if args.output.suffix.lower() != ".wav" or not 0.5 <= args.tempo <= 2.0:
        parser.error("出力は .wav、--tempo は 0.5〜2.0 を指定してください")
    if args.text_file.resolve() == args.output.resolve():
        parser.error("台本と出力先を分けてください")
    try:
        text = args.text_file.read_text(encoding="utf-8-sig").strip()
        if not text:
            raise ValueError("台本を入力してください")
        render(text, args.output, model=model, voice=args.voice, tempo=args.tempo)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")
    print(f"{args.output} ({model} / {args.voice})")


if __name__ == "__main__":
    main()

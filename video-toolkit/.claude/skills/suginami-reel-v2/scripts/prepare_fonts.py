"""Fetch the pinned Zen Maru Gothic fonts and license for a V2 package."""
import argparse
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen


BASE = "https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/zenmarugothic/"
FILES = {
    "ZenMaruGothic-Bold.ttf": "fe24426b9c8b5523a0146a8235c8674eccf0493af354a53ec895c3596d9eb745",
    "ZenMaruGothic-Medium.ttf": "3cfdb98a13571ede17fcc769f5093a97c38b80a7b9b2ab754a26b4d822092b3b",
    "OFL.txt": "2a20cf7ce1909d8ee1e949095d340f7d7656705f7c810a2d6faf56800ad0cb3d",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    folder = parser.parse_args().package / "fonts"
    folder.mkdir(parents=True, exist_ok=True)
    for filename, digest in FILES.items():
        destination = folder / filename
        if destination.is_file() and sha256(destination.read_bytes()).hexdigest() == digest:
            continue
        with urlopen(BASE + filename, timeout=20) as response:
            payload = response.read(5_000_000)
        if sha256(payload).hexdigest() != digest:
            parser.exit(1, f"フォントのSHA-256が一致しません。{filename}\n")
        temporary = destination.with_suffix(destination.suffix + ".partial")
        temporary.write_bytes(payload)
        temporary.replace(destination)


if __name__ == "__main__":
    main()

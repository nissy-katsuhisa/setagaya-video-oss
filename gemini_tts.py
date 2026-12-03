"""Run the video-toolkit command from its former path."""
from pathlib import Path
import runpy
import sys


if __name__ == "__main__":
    entry = Path(__file__).resolve().parent / "video-toolkit" / Path(__file__).name
    sys.path.insert(0, str(entry.parent))
    runpy.run_path(str(entry), run_name="__main__")

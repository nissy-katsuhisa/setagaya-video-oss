"""Keep the original local dashboard server available."""
from pathlib import Path

from dashboard.serve import main


if __name__ == "__main__":
    main(directory=Path(__file__).resolve().with_name("dist"))

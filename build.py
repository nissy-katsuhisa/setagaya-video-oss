"""Keep the original dashboard launcher available."""
from pathlib import Path

from dashboard.build import main


if __name__ == "__main__":
    main(default_output=Path(__file__).resolve().with_name("dist"))

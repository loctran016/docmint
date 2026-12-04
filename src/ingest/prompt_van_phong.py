"""In the copyable Vietnamese writing-style prompt."""

from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.core.prompts import render_prompt


def main():
    print("\n  === BẮT ĐẦU PROMPT ===\n")
    print(render_prompt("prompt_van_phong"))
    print("\n  === KẾT THÚC PROMPT ===")


if __name__ == "__main__":
    main()

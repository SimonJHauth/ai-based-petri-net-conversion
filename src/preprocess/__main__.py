"""Zeigt die IR einer Eingabedatei und die Größenreduktion an.

Aufruf: python -m src.preprocess "benchmark-set/Loan Application.json" [--hierarchical] [--extras]
"""

import argparse
from pathlib import Path

from src.preprocess import load_ir


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--hierarchical", action="store_true", help="Unterprozesse nicht einbetten")
    parser.add_argument("--extras", action="store_true", help="Ressourcen/Trigger/Zeiten mit ausgeben")
    args = parser.parse_args()

    net = load_ir(args.input, "hierarchical" if args.hierarchical else "flat")
    ir_json = net.to_llm_json(include_extras=args.extras)
    print(ir_json)

    before = len(args.input.read_text(encoding="utf-8"))
    after = len(ir_json)
    print(
        f"\nZeichen: {before} -> {after} ({(before - after) / before:.1%} weniger); "
        f"grob geschätzte Tokens (~4 Zeichen/Token): {before // 4} -> {after // 4}"
    )


if __name__ == "__main__":
    main()

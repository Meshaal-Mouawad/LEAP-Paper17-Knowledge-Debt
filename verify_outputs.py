"""Verify regenerated scientific files against the frozen SHA-256 values."""

import argparse
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SUITES = {
    "P4_run01": "base",
    "P4_horizon_run01": "horizon",
    "P8_retirement_run01": "retirement",
}
OUTPUTS = ("results.json", "cell_results.csv", "interaction_contrasts.csv", "plan_event_ledger.csv")
REFERENCE_TABLES = ("cell_results.csv", "interaction_contrasts.csv")


def check_digest(path, expected):
    if not path.is_file():
        raise SystemExit(f"Missing output: {path}")
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != expected:
        raise SystemExit(f"SHA-256 mismatch: {path}\nExpected {expected}\n     Got {digest}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rerun", type=Path, default=ROOT / "rerun",
                        help="Directory containing regenerated base, horizon and retirement suites.")
    args = parser.parse_args()

    expected = {}
    for line in (ROOT / "expected_outputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, path = line.split()
        if path in expected or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise SystemExit(f"Invalid checksum entry: {line}")
        expected[path] = digest
    required_paths = {f"results/{suite}/{name}" for suite in SUITES for name in OUTPUTS}
    if expected.keys() != required_paths:
        raise SystemExit("The checksum manifest must cover all twelve deterministic outputs.")

    for frozen, rerun in SUITES.items():
        for name in OUTPUTS:
            reference = f"results/{frozen}/{name}"
            check_digest(args.rerun / rerun / name, expected[reference])
            if name in REFERENCE_TABLES:
                check_digest(ROOT / reference, expected[reference])
            print(f"{reference} matched its frozen SHA-256 checksum.")

    print("12/12 deterministic outputs and 6/6 archived reference tables matched.")


if __name__ == "__main__":
    main()

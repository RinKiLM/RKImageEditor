"""Run each offline test with its own application and Qt process."""
import argparse
import subprocess
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent


def main():
    cases = {p.stem.removeprefix("test_"): p for p in sorted(TESTS.glob("test_*.py"))}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*", help="Default: " + ", ".join(cases))
    selected = parser.parse_args().cases or list(cases)
    for name in selected:
        if name not in cases:
            parser.error(f"Unknown test {name}. Available: {', '.join(cases)}")
    for name in selected:
        print(f"Running {name}", flush=True)
        subprocess.run([sys.executable, "-X", "utf8", str(cases[name])], check=True, timeout=150)
    print(f"Passed {len(selected)} offline checks.")


if __name__ == "__main__":
    main()

"""Populate the untracked development dependencies from an existing desktop installation."""
import argparse
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_verified(source, destination, checksums):
    for name, expected in checksums.items():
        target = destination / name
        if target.exists():
            if digest(target) != expected:
                raise ValueError(f"Existing file differs from manifest: {target}")
            continue
        original = source / name
        if digest(original) != expected:
            raise ValueError(f"Source file differs from manifest: {original}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installation", type=Path, help="Directory containing RK图像编辑器.exe")
    args = parser.parse_args()
    source = args.installation.resolve()
    if not (source / "RK图像编辑器.exe").is_file():
        parser.error(f"Desktop application missing from {source}")
    app = ROOT / "app"
    checksums = json.loads((ROOT / "tools/model-checksums.json").read_bytes())
    copy_verified(source, app, checksums)
    dlls = json.loads((ROOT / "tools/windows-dlls.json").read_bytes())
    copy_verified(source / "_internal", ROOT / ".local/windows-runtime", dlls)
    if (source / "ui_libs/PySide6").is_dir():
        shutil.copytree(source / "ui_libs", app / "ui_libs", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    elif not (app / "ui_libs/PySide6").is_dir() and importlib.util.find_spec("PySide6") is None:
        parser.exit(1, "Install requirements-dev.txt in the development Python for PySide6.\n")
    print(f"Development dependencies ready: {len(checksums)} models verified.")


if __name__ == "__main__":
    main()

"""Build and smoke-test a Windows distribution from this checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from prepare_local import copy_verified

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
APP = ROOT / "app"
NAME = "RK图像编辑器"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_resources(stage):
    names = (TOOLS / "distribution-files.txt").read_text("utf-8").splitlines()
    models = json.loads((TOOLS / "model-checksums.json").read_bytes())
    for name in names:
        path = Path(name)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"Invalid public asset path: {name}")
        parent = ROOT / "docs" if len(path.parts) == 1 and path.suffix == ".md" else APP
        source = parent / path
        if name in models and sha256(source) != models[name]:
            raise ValueError(f"Model checksum mismatch: {name}")
        target = stage / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-only", action="store_true", help="Build and test without publishing a ZIP")
    args = parser.parse_args()
    sys.path[:0] = [str(ROOT / ".build-libs"), str(APP / "ui_libs"), str(APP)]
    from PyInstaller.__main__ import run

    build = ROOT / ".build"
    build.mkdir(exist_ok=True)
    # Separate staging folders allow parallel worktrees and keep a failed build inspectable.
    job = Path(tempfile.mkdtemp(prefix="windows-", dir=build))
    run([str(TOOLS / "RKImageEditor.spec"), "--distpath", str(job / "dist"), "--workpath", str(job / "work")])
    stage = job / "dist" / NAME
    copy_resources(stage)
    dlls = json.loads((TOOLS / "windows-dlls.json").read_bytes())
    copy_verified(ROOT / ".local/windows-runtime", stage / "_internal", dlls)
    public = sorted(p for p in stage.rglob("*") if p.is_file())
    manifest = {p.relative_to(stage).as_posix(): sha256(p) for p in public}
    manifest_file = stage / "文件校验.json"
    manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    public.append(manifest_file)
    diagnostics = job / "diagnostics"
    env = dict(os.environ, LOCALAPPDATA=str(job / "profile"), QT_QPA_PLATFORM="offscreen")
    subprocess.run([str(stage / (NAME + ".exe")), "--self-test", str(diagnostics)],
                   cwd=stage, env=env, check=True, timeout=120)
    report = json.loads((diagnostics / "app_diagnostic.json").read_bytes())
    version = report["title"].removeprefix(NAME + " ")
    if not (report["ok"] and report["frozen"] and re.fullmatch(r"\d+(?:\.\d+)+", version)):
        raise RuntimeError(f"Unexpected desktop diagnostic: {diagnostics}")
    print(f"Verified {version} in {stage}", flush=True)
    if args.stage_only:
        return
    releases = ROOT / "releases"
    releases.mkdir(exist_ok=True)
    final = releases / f"{NAME}_{version}_Windows应用.zip"
    if final.exists():
        raise FileExistsError(f"Release already exists: {final}")
    pending = job / "release.zip"
    with zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as bundle:
        for path in public:
            bundle.write(path, (Path(NAME) / path.relative_to(stage)).as_posix())
    with zipfile.ZipFile(pending) as bundle:
        if bundle.testzip() is not None:
            raise ValueError("Archive integrity check failed")
    pending.rename(final)  # Windows refuses to replace a concurrent publication.
    print(final)


if __name__ == "__main__":
    main()

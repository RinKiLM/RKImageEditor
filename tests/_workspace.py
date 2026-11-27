"""Isolate one offline regression process from saved application state and credentials."""
import os
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
RUNS = ROOT / ".local/test-runs"
RUNS.mkdir(parents=True, exist_ok=True)
OUT = Path(tempfile.mkdtemp(prefix=Path(sys.argv[0]).stem + "-", dir=RUNS))
os.environ["LOCALAPPDATA"] = str(OUT / "profile")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path[:0] = [str(APP), str(APP / "ui_libs")]

import rk_paths

# The UI reads settings, job history and assets relative to BASE at import time.
rk_paths.BASE = OUT / "app"
for folder in ("assets", "prompt_workflows"):
    shutil.copytree(APP / folder, rk_paths.BASE / folder)
vocabulary = Path("models/taggers/wd-swinv2-tagger-v3/selected_tags.csv")
(rk_paths.BASE / vocabulary).parent.mkdir(parents=True)
shutil.copy2(APP / vocabulary, rk_paths.BASE / vocabulary)
shutil.copy2(APP / "qwen_workflow_api.json", rk_paths.BASE)
# UI tests enumerate the model catalog. Inference is exercised separately.
for name in json.loads((ROOT / "tools/model-checksums.json").read_bytes()):
    (rk_paths.BASE / name).touch()
print(f"Test artifacts: {OUT}", flush=True)

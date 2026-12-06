import json
from _workspace import OUT
from rk_app_entry import diagnostic

assert diagnostic(OUT) == 0
report = json.loads((OUT / "app_diagnostic.json").read_bytes())
assert all(report[key] for key in ("ok", "qwen_workflow", "prompt_metadata",
                                   "prompt_comparison", "creative_assistant", "comic_studio",
                                   "video_workspace", "minimax_workspace", "minimax_references"))
print(report["title"], "source diagnostic passed")

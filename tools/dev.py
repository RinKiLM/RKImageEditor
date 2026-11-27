"""Launch the editable application with its local Qt runtime."""
import os
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
sys.path[:0] = [str(APP), str(APP / "ui_libs")]

if __name__ == "__main__":
    # The editor stores API keys under LOCALAPPDATA. Give this checkout its own store.
    profile = APP.parent / ".local/dev-profile"
    profile.mkdir(parents=True, exist_ok=True)
    os.environ["LOCALAPPDATA"] = str(profile)
    from rk_app_entry import main
    raise SystemExit(main())

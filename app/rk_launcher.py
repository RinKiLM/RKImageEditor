"""Entry point with an application-local Qt runtime."""
from pathlib import Path
import sys


def run():
    libraries=Path(__file__).resolve().parent/'ui_libs'
    if not getattr(sys,'frozen',False) and libraries.is_dir(): sys.path.insert(0,str(libraries))
    try:
        from rk_studio import launch
    except ImportError as exc:
        raise SystemExit('界面运行库缺失，请完整解压RK图像编辑器4.0工具包（包括ui_libs）。\n'+str(exc))
    return launch()


if __name__=='__main__': raise SystemExit(run())

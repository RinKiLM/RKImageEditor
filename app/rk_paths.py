"""Writable application resources live beside the EXE in a desktop build."""
import sys
from pathlib import Path

BASE=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent

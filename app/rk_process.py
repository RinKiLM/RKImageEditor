"""Keep bundled Qt/Python DLLs out of the external AI environment."""
import os
import sys
import subprocess
from contextlib import contextmanager

@contextmanager
def external_dlls():
    bundled=os.name=='nt' and getattr(sys,'frozen',False)
    if bundled:
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:yield
    finally:
        if bundled:ctypes.windll.kernel32.SetDllDirectoryW(str(sys._MEIPASS))

def popen(*args,**kwargs):
    with external_dlls():return subprocess.Popen(*args,**kwargs)

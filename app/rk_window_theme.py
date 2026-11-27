"""Theme only this app's native Windows frame; keep normal system controls."""
import sys

def apply_titlebar(window,platform=None):
    if sys.platform!='win32' or platform in ('offscreen','minimal'):return {}
    import ctypes
    from ctypes import wintypes
    api=ctypes.WinDLL('dwmapi').DwmSetWindowAttribute
    api.argtypes=[wintypes.HWND,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD]
    api.restype=ctypes.c_long
    hwnd=int(window.winId());results={}
    # https://learn.microsoft.com/windows/win32/api/dwmapi/ne-dwmapi-dwmwindowattribute
    for attribute,value in [(20,1),(34,0x181818),(35,0x000000),(36,0xf5f5f5)]:
        data=wintypes.DWORD(value)
        results[attribute]=api(hwnd,attribute,ctypes.byref(data),ctypes.sizeof(data))
    return results


def install_dialog_theme(app):
    from PySide6.QtCore import QObject,QEvent
    from PySide6.QtWidgets import QDialog
    if hasattr(app,'rk_dialog_theme'):return
    class DialogTheme(QObject):
        def eventFilter(self,widget,event):
            if event.type()==QEvent.Type.Show and isinstance(widget,QDialog):
                apply_titlebar(widget,app.platformName())
            return False
    app.rk_dialog_theme=DialogTheme(app);app.installEventFilter(app.rk_dialog_theme)

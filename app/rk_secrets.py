"""Optional Windows DPAPI storage; keys never enter normal settings or exports."""
import base64,ctypes,json,os
from pathlib import Path
from ctypes import wintypes

def key_file():
    return Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'RKImageEditor'/'api_keys.dpapi'

def crypt(data,decrypt=False):
    if os.name!='nt':raise RuntimeError('记住密钥仅支持 Windows；可改用本次会话或环境变量。')
    class Blob(ctypes.Structure):_fields_=[('cbData',wintypes.DWORD),('pbData',ctypes.POINTER(ctypes.c_ubyte))]
    buf=ctypes.create_string_buffer(data);src=Blob(len(data),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte)));out=Blob()
    fn=ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    fn.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)];fn.restype=wintypes.BOOL
    if not fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(out)):raise RuntimeError('Windows 密钥保护失败。')
    try:return ctypes.string_at(out.pbData,out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree.argtypes=[ctypes.c_void_p]
        ctypes.windll.kernel32.LocalFree(out.pbData)

def load_keys():
    try:return json.loads(crypt(key_file().read_bytes(),True))
    except (OSError,ValueError,RuntimeError):return {}

def save_key(provider,key):
    values=load_keys()
    if key:values[provider]=key
    else:values.pop(provider,None)
    path=key_file();path.parent.mkdir(parents=True,exist_ok=True)
    if not values:path.unlink(missing_ok=True);return
    temp=path.with_suffix('.tmp');temp.write_bytes(crypt(json.dumps(values).encode('utf-8')));temp.replace(path)

import ctypes,os
from ctypes import wintypes

def _api():
    if os.name!='nt':raise RuntimeError('Use Ctrl+C on this platform')
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];k.OpenProcess.restype=wintypes.HANDLE
    k.CloseHandle.argtypes=[wintypes.HANDLE]
    k.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)]
    k.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
    k.TerminateProcess.argtypes=[wintypes.HANDLE,wintypes.UINT]
    return k

def _read(k,handle):
    times=[wintypes.FILETIME() for _ in range(4)]
    if not k.GetProcessTimes(handle,*[ctypes.byref(t) for t in times]):raise RuntimeError('Cannot verify process creation time')
    size=wintypes.DWORD(32768);buffer=ctypes.create_unicode_buffer(size.value)
    if not k.QueryFullProcessImageNameW(handle,0,buffer,ctypes.byref(size)):raise RuntimeError('Cannot verify process executable')
    return {'birth':(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime,'exe':buffer.value}

def identity(pid):
    k=_api();handle=k.OpenProcess(0x1000,False,int(pid))
    if not handle:return None
    try:return _read(k,handle)
    finally:k.CloseHandle(handle)

def terminate_verified(pid,expected):
    k=_api();handle=k.OpenProcess(0x1001,False,int(pid))
    if not handle:return False
    try:
        actual=_read(k,handle)
        if actual['birth']!=expected['birth'] or os.path.normcase(actual['exe'])!=os.path.normcase(expected['exe']):raise RuntimeError('Process identity changed; refusing to stop it')
        if not k.TerminateProcess(handle,0):raise RuntimeError('Could not stop the verified dashboard process')
        return True
    finally:k.CloseHandle(handle)

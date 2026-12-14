"""Observe a suspended SCIAuto worker's actual Windows token and mitigations."""
import ctypes as ct
from ctypes import wintypes as w
if __package__:
    from . import worker_port as port
else:
    import worker_port as port


def verify(condition, message):
    if not condition:
        raise ValueError(message)


def token_evidence(handle):
    adv = ct.WinDLL("advapi32",use_last_error=True)
    token = w.HANDLE()
    verify(adv.OpenProcessToken(w.HANDLE(handle),8,ct.byref(token)),"observer token")
    try:
        def info(kind):
            size = w.DWORD()
            adv.GetTokenInformation(token,kind,None,0,ct.byref(size))
            buf = ct.create_string_buffer(size.value)
            verify(adv.GetTokenInformation(token,kind,buf,size,ct.byref(size)),"observer token info")
            return buf
        label = info(25)
        sid = ct.c_void_p.from_buffer(label).value
        string = w.LPWSTR()
        verify(adv.ConvertSidToStringSidW(ct.c_void_p(sid),ct.byref(string)),"integrity sid")
        try:
            il = string.value
        finally:
            free = ct.WinDLL("kernel32").LocalFree
            free.argtypes=[ct.c_void_p]
            free(ct.cast(string,ct.c_void_p))
        policies = {}
        get = port.api("GetProcessMitigationPolicy",w.BOOL,[w.HANDLE,ct.c_int,ct.c_void_p,ct.c_size_t])
        for name,kind in (("dynamic",2),("win32k",4),("children",13)):
            field = w.DWORD()
            verify(get(handle,kind,ct.byref(field),4),"observer mitigation "+name)
            policies[name] = field.value
        result={"integrity":il,"restricted":bool(adv.IsTokenRestricted(token)),
                "restricting_sid_count":w.DWORD.from_buffer(info(11)).value,"mitigations":policies}
        verify(il=="S-1-16-4096" and result["restricted"] and result["restricting_sid_count"]==4,"worker token")
        verify(all(bits&1 for bits in policies.values()),"mitigation bits")
        return result
    finally:
        port.close_handle(token)

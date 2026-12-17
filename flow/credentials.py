"""Refresh tokens stay in the OS vault. Never fall back to files or command arguments."""
import ctypes as c
import sys


class Vault:
    def get(self, key):
        return self._access(key, "read")

    def save(self, key, token):
        self._access(key, "write", token.encode())

    def delete(self, key):
        self._access(key, "delete")

    def _access(self, key, action, data=None):
        if sys.platform == "darwin":
            return _keychain(key.encode(), action, data)
        if sys.platform == "win32":
            return _credential("Flow/Google/" + key, action, data)
        raise OSError("Unsupported credential store")


def _keychain(account, action, data):
    security = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    core = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    service = b"Flow Google Drive"
    lookup = (None, len(service), service, len(account), account)
    length, content, item = c.c_uint32(), c.c_void_p(), c.c_void_p()
    status = security.SecKeychainFindGenericPassword(
        *lookup, c.byref(length), c.byref(content), c.byref(item))
    if status == -25300:  # errSecItemNotFound
        if action != "write":
            return None
        status = security.SecKeychainAddGenericPassword(*lookup, len(data), data, None)
    elif status == 0:
        try:
            if action == "read":
                return c.string_at(content, length.value).decode()
            if action == "delete":
                status = security.SecKeychainItemDelete(item)
            else:
                status = security.SecKeychainItemModifyAttributesAndData(item, None, len(data), data)
        finally:
            security.SecKeychainItemFreeContent(None, content)
            core.CFRelease(item)
    if status:
        raise OSError("Keychain unavailable")


def _credential(target, action, data):
    from ctypes.wintypes import DWORD, FILETIME, LPWSTR

    class Credential(c.Structure):
        _fields_ = [("Flags", DWORD), ("Type", DWORD), ("TargetName", LPWSTR),
                    ("Comment", LPWSTR), ("LastWritten", FILETIME), ("Size", DWORD),
                    ("Blob", c.c_void_p), ("Persist", DWORD), ("Count", DWORD),
                    ("Attributes", c.c_void_p), ("Alias", LPWSTR), ("UserName", LPWSTR)]

    api = c.WinDLL("advapi32", use_last_error=True)
    if action == "write":
        blob = c.create_string_buffer(data)
        item = Credential(Type=1, TargetName=target, Size=len(data), Blob=c.addressof(blob),
                          Persist=2, UserName="Flow")  # CRED_PERSIST_LOCAL_MACHINE
        if api.CredWriteW(c.byref(item), 0):
            return
    elif action == "delete":
        if api.CredDeleteW(target, 1, 0):
            return
    else:
        ptr = c.POINTER(Credential)()
        if api.CredReadW(target, 1, 0, c.byref(ptr)):
            try:
                return c.string_at(ptr.contents.Blob, ptr.contents.Size).decode()
            finally:
                api.CredFree(ptr)
    if action != "write" and c.get_last_error() == 1168:  # ERROR_NOT_FOUND
        return None
    raise OSError("Credential Manager unavailable")

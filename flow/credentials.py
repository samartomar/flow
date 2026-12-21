"""Refresh tokens stay in the OS vault. Never fall back to files or command arguments.

macOS note on ``SecKeychain*`` deprecation:
    ``SecKeychainFindGenericPassword``, ``SecKeychainAddGenericPassword``, and the
    associated ``SecKeychainItem*`` functions are deprecated in newer macOS SDKs, but
    ``SecItem*`` with the Data Protection keychain (``kSecUseDataProtectionKeychain``)
    requires a signed app bundle with keychain-access-groups entitlements, which
    unsigned CLI / ``uv run flow`` launches do not have.

    Migration path once Flow ships exclusively as an entitled Developer ID bundle:
    1. Read first from ``SecItemCopyMatching`` (Data Protection keychain, service
       ``"Flow Google Drive"``, account ``key``).
    2. On ``errSecItemNotFound``, fall back once to ``SecKeychainFindGenericPassword``,
       copy any found token into ``SecItemAdd``, and remove the legacy item with
       ``SecKeychainItemDelete``.
    3. Route all new ``save`` and ``delete`` calls through ``SecItemAdd`` /
       ``SecItemUpdate`` / ``SecItemDelete``.
"""
import ctypes as c
import functools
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


@functools.lru_cache(maxsize=1)
def _mac_libs():
    security = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    core = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

    security.SecKeychainFindGenericPassword.argtypes = [
        c.c_void_p, c.c_uint32, c.c_char_p, c.c_uint32, c.c_char_p,
        c.POINTER(c.c_uint32), c.POINTER(c.c_void_p), c.POINTER(c.c_void_p),
    ]
    security.SecKeychainFindGenericPassword.restype = c.c_int32

    security.SecKeychainAddGenericPassword.argtypes = [
        c.c_void_p, c.c_uint32, c.c_char_p, c.c_uint32, c.c_char_p,
        c.c_uint32, c.c_void_p, c.POINTER(c.c_void_p),
    ]
    security.SecKeychainAddGenericPassword.restype = c.c_int32

    security.SecKeychainItemDelete.argtypes = [c.c_void_p]
    security.SecKeychainItemDelete.restype = c.c_int32

    security.SecKeychainItemModifyAttributesAndData.argtypes = [
        c.c_void_p, c.c_void_p, c.c_uint32, c.c_void_p,
    ]
    security.SecKeychainItemModifyAttributesAndData.restype = c.c_int32

    security.SecKeychainItemFreeContent.argtypes = [c.c_void_p, c.c_void_p]
    security.SecKeychainItemFreeContent.restype = c.c_int32

    core.CFRelease.argtypes = [c.c_void_p]
    core.CFRelease.restype = None
    return security, core


def _keychain(account, action, data):
    security, core = _mac_libs()
    service = b"Flow Google Drive"
    lookup = (None, len(service), service, len(account), account)
    length, content, item = c.c_uint32(), c.c_void_p(), c.c_void_p()
    len_ptr = c.byref(length) if action == "read" else None
    content_ptr = c.byref(content) if action == "read" else None
    status = security.SecKeychainFindGenericPassword(
        *lookup, len_ptr, content_ptr, c.byref(item))
    if status == -25300:  # errSecItemNotFound
        if action != "write":
            return None
        status = security.SecKeychainAddGenericPassword(*lookup, len(data), data, None)
    elif status == 0:
        try:
            if action == "read":
                if not content.value:
                    if length.value == 0:
                        return ""
                    raise OSError("Keychain returned empty credential pointer")
                try:
                    return c.string_at(content.value, length.value).decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise OSError("Keychain credential encoding invalid") from exc
            if action == "delete":
                status = security.SecKeychainItemDelete(item)
            else:
                status = security.SecKeychainItemModifyAttributesAndData(item, None, len(data), data)
        finally:
            if action == "read" and content.value:
                security.SecKeychainItemFreeContent(None, content)
            if item.value:
                core.CFRelease(item)
    if status:
        raise OSError(f"Keychain unavailable (status {status})")


@functools.lru_cache(maxsize=1)
def _win_api():
    from ctypes.wintypes import BOOL, DWORD, FILETIME, LPWSTR

    class Credential(c.Structure):
        _fields_ = [("Flags", DWORD), ("Type", DWORD), ("TargetName", LPWSTR),
                    ("Comment", LPWSTR), ("LastWritten", FILETIME), ("Size", DWORD),
                    ("Blob", c.c_void_p), ("Persist", DWORD), ("Count", DWORD),
                    ("Attributes", c.c_void_p), ("Alias", LPWSTR), ("UserName", LPWSTR)]

    api = c.WinDLL("advapi32", use_last_error=True)
    api.CredWriteW.argtypes = [c.POINTER(Credential), DWORD]
    api.CredWriteW.restype = BOOL

    api.CredDeleteW.argtypes = [LPWSTR, DWORD, DWORD]
    api.CredDeleteW.restype = BOOL

    api.CredReadW.argtypes = [LPWSTR, DWORD, DWORD, c.POINTER(c.POINTER(Credential))]
    api.CredReadW.restype = BOOL

    api.CredFree.argtypes = [c.c_void_p]
    api.CredFree.restype = None
    return api, Credential


def _credential(target, action, data):
    api, Credential = _win_api()
    if action == "write":
        blob = c.create_string_buffer(data)
        try:
            item = Credential(Type=1, TargetName=target, Size=len(data),
                              Blob=c.addressof(blob) if data else None,
                              Persist=2, UserName="Flow")  # CRED_PERSIST_LOCAL_MACHINE
            if api.CredWriteW(c.byref(item), 0):
                return
        finally:
            if data:
                c.memset(c.addressof(blob), 0, len(data))
    elif action == "delete":
        if api.CredDeleteW(target, 1, 0):
            return
    else:
        ptr = c.POINTER(Credential)()
        if api.CredReadW(target, 1, 0, c.byref(ptr)):
            try:
                if not ptr:
                    raise OSError("Credential Manager returned empty pointer")
                if not ptr.contents.Blob:
                    if ptr.contents.Size == 0:
                        return ""
                    raise OSError("Credential Manager returned empty blob")
                try:
                    return c.string_at(ptr.contents.Blob, ptr.contents.Size).decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise OSError("Credential Manager credential encoding invalid") from exc
            finally:
                if ptr:
                    api.CredFree(ptr)
    err = c.get_last_error()
    if action != "write" and err == 1168:  # ERROR_NOT_FOUND
        return None
    raise OSError(f"Credential Manager unavailable (error {err})")

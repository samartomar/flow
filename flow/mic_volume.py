"""Cross-platform system microphone input volume control (macOS & Windows).

Pure Python stdlib (zero external dependencies, zero network imports):
- macOS: `/usr/bin/osascript` reading/setting `input volume`.
- Windows: `ctypes` binding to WASAPI Core Audio
  (`IMMDeviceEnumerator` -> `IMMDevice` -> `IAudioEndpointVolume`), guarded
  inside functions so importing this module on non-Windows platforms never loads
  `ole32`.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys

_OSASCRIPT = "/usr/bin/osascript"
_TIMEOUT_SEC = 2.0

# -- Windows Core Audio COM definitions ----------------------------------------


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(d1: int, d2: int, d3: int, d4: tuple[int, ...]) -> _GUID:
    return _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))


# CLSID_MMDeviceEnumerator {BCDE0395-E52F-467C-8E3D-C4579291692E}
_CLSID_MM_DEVICE_ENUMERATOR = _guid(
    0xBCDE0395, 0xE52F, 0x467C, (0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E)
)
# IID_IMMDeviceEnumerator {A95664D2-9614-4F35-A746-DE8DB63617E6}
_IID_IMM_DEVICE_ENUMERATOR = _guid(
    0xA95664D2, 0x9614, 0x4F35, (0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6)
)
# IID_IAudioEndpointVolume {5CDF2C82-841E-4546-9722-0CF74078229A}
_IID_IAUDIO_ENDPOINT_VOLUME = _guid(
    0x5CDF2C82, 0x841E, 0x4546, (0x97, 0x22, 0x0C, 0xF7, 0x40, 0x78, 0x22, 0x9A)
)
_GUID_NULL = _guid(0, 0, 0, (0, 0, 0, 0, 0, 0, 0, 0))

_COINIT_MULTITHREADED = 0x0
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106
_CLSCTX_ALL = 23
_E_CAPTURE = 1
_E_CONSOLE = 0
_E_COMMUNICATIONS = 2

# COM vtable slot indices (0-2 are IUnknown: QueryInterface, AddRef, Release).
_SLOT_RELEASE = 2
_SLOT_IMMDEVICE_ACTIVATE = 3
_SLOT_ENUM_GET_DEFAULT_ENDPOINT = 4
_SLOT_ENDPOINT_SET_MASTER_SCALAR = 7
_SLOT_ENDPOINT_GET_MASTER_SCALAR = 9
_SLOT_ENDPOINT_SET_MUTE = 14


def _clamp_volume(volume: int) -> int:
    return max(0, min(100, int(volume)))


def _hr_hex(hr: int) -> str:
    return f"0x{hr & 0xFFFFFFFF:08x}"


# -- macOS ---------------------------------------------------------------------


def _mac_get_volume() -> int | None:
    try:
        proc = subprocess.run(
            [_OSASCRIPT, "-e", "input volume of (get volume settings)"],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SEC,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    raw = (proc.stdout or "").strip()
    if not raw or raw.casefold() == "missing value":
        return None
    try:
        return _clamp_volume(int(round(float(raw))))
    except ValueError:
        return None


def _mac_set_volume(level: int) -> tuple[bool, int | None, str]:
    target = _clamp_volume(level)
    try:
        proc = subprocess.run(
            [_OSASCRIPT, "-e", f"set volume input volume {target}"],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SEC,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, None, "Timed out updating macOS microphone input volume."
    except OSError as exc:
        return False, None, f"Could not run osascript: {exc}"
    if proc.returncode != 0:
        err = (proc.stderr or "").strip() or f"osascript exited with status {proc.returncode}"
        return False, None, err
    actual = _mac_get_volume()
    return True, actual if actual is not None else target, ""


# -- Windows -------------------------------------------------------------------


def _vtable_call(com_ptr: ctypes.c_void_p, slot: int, restype, *argtypes):
    vtbl_ptr = ctypes.cast(com_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_addr = vtbl_ptr[slot]
    factory = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
    return factory(restype, ctypes.c_void_p, *argtypes)(fn_addr)


def _release(com_ptr: ctypes.c_void_p | None) -> None:
    if com_ptr and com_ptr.value:
        try:
            release = _vtable_call(com_ptr, _SLOT_RELEASE, ctypes.c_ulong)
            release(com_ptr)
        except Exception:
            pass


def _with_win_endpoint(fn):
    ole32 = ctypes.WinDLL("ole32")  # type: ignore[attr-defined]
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None

    hr_init = int(ole32.CoInitializeEx(None, _COINIT_MULTITHREADED))
    need_uninit = hr_init in (0, 1)
    if hr_init < 0 and hr_init != _RPC_E_CHANGED_MODE:
        return None, hr_init

    enum_ptr = ctypes.c_void_p()
    dev_ptr = ctypes.c_void_p()
    ep_ptr = ctypes.c_void_p()
    try:
        hr = int(
            ole32.CoCreateInstance(
                ctypes.byref(_CLSID_MM_DEVICE_ENUMERATOR),
                None,
                _CLSCTX_ALL,
                ctypes.byref(_IID_IMM_DEVICE_ENUMERATOR),
                ctypes.byref(enum_ptr),
            )
        )
        if hr < 0 or not enum_ptr.value:
            return None, hr

        get_default = _vtable_call(
            enum_ptr,
            _SLOT_ENUM_GET_DEFAULT_ENDPOINT,
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = int(get_default(enum_ptr, _E_CAPTURE, _E_CONSOLE, ctypes.byref(dev_ptr)))
        if hr < 0 or not dev_ptr.value:
            dev_ptr = ctypes.c_void_p()
            hr = int(get_default(enum_ptr, _E_CAPTURE, _E_COMMUNICATIONS, ctypes.byref(dev_ptr)))
        if hr < 0 or not dev_ptr.value:
            return None, hr

        activate = _vtable_call(
            dev_ptr,
            _SLOT_IMMDEVICE_ACTIVATE,
            ctypes.c_long,
            ctypes.POINTER(_GUID),
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = int(
            activate(
                dev_ptr,
                ctypes.byref(_IID_IAUDIO_ENDPOINT_VOLUME),
                _CLSCTX_ALL,
                None,
                ctypes.byref(ep_ptr),
            )
        )
        if hr < 0 or not ep_ptr.value:
            return None, hr

        return fn(ep_ptr), 0
    finally:
        _release(ep_ptr)
        _release(dev_ptr)
        _release(enum_ptr)
        if need_uninit:
            ole32.CoUninitialize()


def _win_read_scalar(ep_ptr: ctypes.c_void_p) -> tuple[int, int | None]:
    getter = _vtable_call(
        ep_ptr,
        _SLOT_ENDPOINT_GET_MASTER_SCALAR,
        ctypes.c_long,
        ctypes.POINTER(ctypes.c_float),
    )
    level = ctypes.c_float(0.0)
    hr = int(getter(ep_ptr, ctypes.byref(level)))
    if hr < 0:
        return hr, None
    return 0, _clamp_volume(int(round(level.value * 100.0)))


def _win_get_volume() -> int | None:
    try:
        result, hr = _with_win_endpoint(_win_read_scalar)
    except (OSError, AttributeError, ValueError):
        return None
    if hr < 0 or result is None:
        return None
    res_hr, vol = result
    return vol if res_hr >= 0 else None


def _win_set_volume(level: int) -> tuple[bool, int | None, str]:
    target = _clamp_volume(level)

    def apply(ep_ptr: ctypes.c_void_p) -> tuple[int, int | None]:
        setter = _vtable_call(
            ep_ptr,
            _SLOT_ENDPOINT_SET_MASTER_SCALAR,
            ctypes.c_long,
            ctypes.c_float,
            ctypes.POINTER(_GUID),
        )
        hr = int(setter(ep_ptr, ctypes.c_float(target / 100.0), ctypes.byref(_GUID_NULL)))
        if hr < 0:
            return hr, None
        if target > 0:
            try:
                set_mute = _vtable_call(
                    ep_ptr,
                    _SLOT_ENDPOINT_SET_MUTE,
                    ctypes.c_long,
                    ctypes.c_int,
                    ctypes.POINTER(_GUID),
                )
                set_mute(ep_ptr, 0, ctypes.byref(_GUID_NULL))
            except Exception:
                pass
        read_hr, actual = _win_read_scalar(ep_ptr)
        return 0, actual if read_hr >= 0 and actual is not None else target

    try:
        result, hr = _with_win_endpoint(apply)
    except (OSError, AttributeError, ValueError) as exc:
        return False, None, f"Could not access Windows audio endpoint: {exc}"
    if hr < 0 or result is None:
        return False, None, f"Windows audio returned {_hr_hex(hr)}"
    res_hr, actual = result
    if res_hr < 0:
        return False, None, f"Windows audio returned {_hr_hex(res_hr)}"
    return True, actual if actual is not None else target, ""


# -- Public API ----------------------------------------------------------------


def get_input_volume() -> int | None:
    """Return the system microphone input volume (0..100), or None if unavailable."""
    if sys.platform == "darwin":
        return _mac_get_volume()
    if sys.platform == "win32":
        return _win_get_volume()
    return None


def set_input_volume(volume: int) -> tuple[bool, int | None, str]:
    """Set the system microphone input volume (0..100).

    Returns `(ok, actual_volume, error_message)`.
    """
    if isinstance(volume, bool) or not isinstance(volume, int):
        return False, None, "Choose a microphone volume between 0 and 100."
    target = _clamp_volume(volume)
    if sys.platform == "darwin":
        return _mac_set_volume(target)
    if sys.platform == "win32":
        return _win_set_volume(target)
    return False, None, "System microphone volume control is not available on this platform."

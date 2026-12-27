"""任务栏进度条（ITaskbarList3）。

抓取期间向导会被游戏窗口盖住，任务栏上的进度条是唯一能一直看到的“还在干活”的信号。
拿不到 COM 接口时静默降级，不影响主流程。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes  # noqa: F401  (GUID 结构需要)

CLSID_TASKBAR_LIST = "{56FDF344-FD6D-11d0-958A-006097C9A090}"
# 这台机器上 ITaskbarList3 的 IID 会返回 E_NOINTERFACE，ITaskbarList4 可以；
# List4 继承 List3，SetProgressValue/SetProgressState 的虚表下标不变。
IID_TASKBAR_LIST4 = "{C43DC798-95D1-4BEA-9030-BB99E2983A1A}"
CLSCTX_INPROC_SERVER = 1

TBPF_NOPROGRESS = 0
TBPF_INDETERMINATE = 1
TBPF_NORMAL = 2


class GUID(ctypes.Structure):
    _fields_ = (
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    )


def _guid(text: str) -> GUID:
    value = GUID()
    if ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(value)) != 0:
        raise OSError(f"CLSIDFromString 失败: {text}")
    return value


def _method(pointer: ctypes.c_void_p, index: int, *argtypes: object):
    """取 COM 虚表里的第 index 个方法（0/1/2 是 QueryInterface/AddRef/Release）。"""
    vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0]
    address = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[index]
    prototype = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)
    return prototype(address)


class TaskbarProgress:
    """只用到 ITaskbarList3 的 SetProgressState / SetProgressValue。"""

    def __init__(self) -> None:
        self._list: ctypes.c_void_p | None = None
        self._failed = False

    def _ensure(self) -> ctypes.c_void_p | None:
        if self._list is not None or self._failed:
            return self._list
        try:
            ctypes.windll.ole32.CoInitializeEx(None, 0x2)  # APARTMENTTHREADED，失败也无所谓
            pointer = ctypes.c_void_p()
            ctypes.windll.ole32.CoCreateInstance(
                ctypes.byref(_guid(CLSID_TASKBAR_LIST)),
                None,
                CLSCTX_INPROC_SERVER,
                ctypes.byref(_guid(IID_TASKBAR_LIST4)),
                ctypes.byref(pointer),
            )
            if not pointer:
                raise OSError("CoCreateInstance 返回空指针")
            _method(pointer, 3)(pointer)  # HrInit
            self._list = pointer
        except Exception:
            self._failed = True
            self._list = None
        return self._list

    def indeterminate(self, hwnd: int) -> None:
        self._set_state(hwnd, TBPF_INDETERMINATE)

    def set_value(self, hwnd: int, done: int, total: int) -> None:
        pointer = self._ensure()
        if pointer is None or total <= 0:
            return
        try:
            _method(pointer, 9, ctypes.c_void_p, ctypes.c_ulonglong, ctypes.c_ulonglong)(
                pointer,
                ctypes.c_void_p(hwnd),
                ctypes.c_ulonglong(done),
                ctypes.c_ulonglong(total),
            )
        except Exception:
            self._failed = True

    def clear(self, hwnd: int) -> None:
        self._set_state(hwnd, TBPF_NOPROGRESS)

    def _set_state(self, hwnd: int, state: int) -> None:
        pointer = self._ensure()
        if pointer is None:
            return
        try:
            _method(pointer, 10, ctypes.c_void_p, ctypes.c_int)(
                pointer, ctypes.c_void_p(hwnd), ctypes.c_int(state)
            )
        except Exception:
            self._failed = True

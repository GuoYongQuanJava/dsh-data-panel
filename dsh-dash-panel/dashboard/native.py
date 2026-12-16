"""Native selection, explicit user confirmation and Windows recycle operation."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
from uuid import UUID


def choose():
    class OpenFile(c.Structure):
        _fields_ = [
            ("size", w.DWORD), ("owner", w.HWND), ("instance", w.HINSTANCE),
            ("filter", w.LPCWSTR), ("custom", w.LPWSTR), ("max_custom", w.DWORD),
            ("index", w.DWORD), ("file", w.LPWSTR), ("max_file", w.DWORD),
            ("name", w.LPWSTR), ("max_name", w.DWORD), ("dir", w.LPCWSTR),
            ("title", w.LPCWSTR), ("flags", w.DWORD), ("offset", w.WORD),
            ("ext", w.WORD), ("default", w.LPCWSTR), ("data", w.LPARAM),
            ("hook", c.c_void_p), ("template", w.LPCWSTR), ("reserved", c.c_void_p),
            ("reserved2", w.DWORD), ("flags_ex", w.DWORD)]
    buf = c.create_unicode_buffer(32768)
    dialog = OpenFile(size=c.sizeof(OpenFile), file=c.cast(buf, w.LPWSTR),
                      max_file=len(buf), filter="ACMI (*.acmi)\0*.acmi\0\0",
                      title="实验数据辅助分析 · 选择原文件", flags=0x8180c)
    if c.windll.comdlg32.GetOpenFileNameW(c.byref(dialog)):
        return Path(buf.value)
    if c.windll.comdlg32.CommDlgExtendedError():
        raise OSError("无法打开文件选择器")


def confirm(text):
    # Yes/No, default No, topmost (the worker has no foreground window).
    return c.windll.user32.MessageBoxW(None, text, "实验数据辅助分析 · 确认删除", 0x40134) == 6


def recycle(path):
    """IFileOperation with FOFX_RECYCLEONDELETE. Never fall back to unlink."""
    if c.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
        raise OSError("仅支持本地固定磁盘回收")
    ptr = c.c_void_p
    ole = c.windll.ole32
    def guid(value):
        return c.create_string_buffer(UUID(value).bytes_le)
    def check(hr):
        if hr < 0:
            raise OSError(f"Windows 回收失败 ({hr & 0xffffffff:08X})")
    def call(obj, slot, *args):
        signature = c.WINFUNCTYPE(c.c_long, ptr, *(type(x) for x in args))
        return signature(c.cast(obj, c.POINTER(c.POINTER(ptr))).contents[slot])(obj, *args)
    check(ole.CoInitializeEx(None, 2))
    op, item = ptr(), ptr()
    try:
        check(ole.CoCreateInstance(guid("3ad05575-8857-4850-9277-11b85bdb8e09"), None, 1,
                                   guid("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8"), c.byref(op)))
        check(c.windll.shell32.SHCreateItemFromParsingName(str(path), None,
              guid("43826d1e-e718-42ee-bc55-a1e261c37bfe"), c.byref(item)))
        # SetOperationFlags, DeleteItem, PerformOperations, GetAnyOperationsAborted
        check(call(op, 5, w.DWORD(0x80000 | 0x100000 | 0x40 | 0x4)))
        check(call(op, 18, item, ptr()))
        check(call(op, 21))
        aborted = w.BOOL()
        check(call(op, 22, c.pointer(aborted)))
        if aborted.value or path.exists():
            raise OSError("未能回收原文件")
    finally:
        if item.value:
            call(item, 2)
        if op.value:
            call(op, 2)
        ole.CoUninitialize()


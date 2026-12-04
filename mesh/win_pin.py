"""Windows: hold a directory so that nothing else can take its place (RA-8885).

The walk that empties a run folder goes by path there. A directory moved aside and replaced
by a junction would be entered, and what lies behind the junction deleted. While a handle
that shares only reading is open on a directory, Windows refuses to rename or remove it, or
anything above it, and to open it for writing. It does not refuse an attributes-only handle,
which can still turn an EMPTY directory into a junction where it stands.
"""
from __future__ import annotations

import contextlib
import ctypes
import os
from typing import Iterator

_LIST = 0x0001  # FILE_LIST_DIRECTORY: sharing rules apply to it, unlike to attribute access
_SHARE_READ = 0x0001  # others may read; not rename, remove or write
_OPEN_EXISTING = 3
_AS_IT_IS = 0x02000000 | 0x00200000  # BACKUP_SEMANTICS (a directory), OPEN_REPARSE_POINT


def _kernel32():
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel


@contextlib.contextmanager
def held(path: str) -> Iterator[None]:
    """Keep what is at `path` there until the block ends; a junction is held itself, never
    followed. Raises OSError if it cannot be held. Elsewhere this does nothing: those walks go
    through directory handles already."""
    if os.name != "nt":
        yield
        return
    kernel = _kernel32()
    handle = kernel.CreateFileW(path, _LIST, _SHARE_READ, None, _OPEN_EXISTING, _AS_IT_IS, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel.CloseHandle(handle)

"""Read which pipes a macOS process has open, in-process through libproc (RA-8681)."""
from __future__ import annotations
import ctypes

# <sys/proc_info.h> and <libproc.h> on macOS
UID_ONLY, _LIST_FDS, _FD_PIPE, _PIPE_INFO = 4, 1, 6, 6


class _FdInfo(ctypes.Structure):
    _fields_ = [("fd", ctypes.c_int32), ("type", ctypes.c_uint32)]


class _PipeFdInfo(ctypes.Structure):
    _fields_ = [("fileinfo", ctypes.c_byte * 24), ("stat", ctypes.c_byte * 136),
                ("handle", ctypes.c_uint64), ("peer", ctypes.c_uint64),
                ("status", ctypes.c_int32), ("reserved", ctypes.c_int32)]


def libproc():
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    lib.proc_listpids.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int]
    lib.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    lib.proc_pidfdinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    return lib


def pipe_ends(lib, pid: int) -> dict[int, tuple[int, int]] | None:
    """fd -> (handle, peer handle) of every pipe pid has open; empty when it exited or is not ours
    to read; None when its file list kept outgrowing the buffer."""
    item_size, spare = ctypes.sizeof(_FdInfo), 64
    for _ in range(3):
        need = lib.proc_pidinfo(pid, _LIST_FDS, 0, None, 0)
        if need <= 0:
            return {}
        buf = (_FdInfo * (need // item_size + spare))()
        got = lib.proc_pidinfo(pid, _LIST_FDS, 0, buf, ctypes.sizeof(buf))
        if got < ctypes.sizeof(buf):  # a full buffer may have been cut short
            return _pipe_infos(lib, pid, buf[:max(0, got) // item_size])
        spare *= 16
    return None


def _pipe_infos(lib, pid: int, items) -> dict[int, tuple[int, int]]:
    ends = {}
    for item in items:
        info = _PipeFdInfo()
        size = ctypes.sizeof(info)
        if item.type == _FD_PIPE and lib.proc_pidfdinfo(pid, item.fd, _PIPE_INFO, ctypes.byref(info), size) == size:
            ends[item.fd] = (info.handle, info.peer)
    return ends

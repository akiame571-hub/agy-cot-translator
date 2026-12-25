"""Small checked Windows primitives. No pywin32 or psutil dependency."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import BinaryIO

_MIB = 1024 * 1024
_WINDOWS = os.name == "nt"

if _WINDOWS:
    import ctypes as ct
    import msvcrt
    from ctypes import wintypes as wt

    SIZE_T = ct.c_size_t
    HANDLE = wt.HANDLE
    INVALID_HANDLE_VALUE = HANDLE(-1).value
    QUERY = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
    TERMINATE = 0x0001
    SET_QUOTA = 0x0100
    SYNCHRONIZE = 0x00100000
    KILL_ON_JOB_CLOSE = 0x2000

    class _Memory(ct.Structure):
        _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD)] + [
            (field, SIZE_T) for field in (
                "peak", "working_set", "peak_paged", "paged", "peak_nonpaged",
                "nonpaged", "pagefile", "peak_pagefile", "private",
            )
        ]

    class _Limits(ct.Structure):
        _fields_ = [
            ("process_time", ct.c_longlong), ("job_time", ct.c_longlong),
            ("flags", wt.DWORD), ("minimum_ws", SIZE_T), ("maximum_ws", SIZE_T),
            ("active", wt.DWORD), ("affinity", SIZE_T), ("priority", wt.DWORD),
            ("scheduling", wt.DWORD),
        ]

    class _Extended(ct.Structure):
        _fields_ = [
            ("basic", _Limits), ("io", ct.c_ulonglong * 6),
            ("process_limit", SIZE_T), ("job_limit", SIZE_T),
            ("peak_process", SIZE_T), ("peak_job", SIZE_T),
        ]

    class _FileInfo(ct.Structure):
        _fields_ = [
            ("attributes", wt.DWORD), ("created", wt.FILETIME), ("access", wt.FILETIME),
            ("write", wt.FILETIME), ("volume", wt.DWORD), ("size_high", wt.DWORD),
            ("size_low", wt.DWORD), ("links", wt.DWORD), ("high", wt.DWORD), ("low", wt.DWORD),
        ]

    _kernel = ct.WinDLL("kernel32", use_last_error=True)

    def _bind(name, result, *args, dll=_kernel):
        func = getattr(dll, name)
        func.argtypes = list(args)
        func.restype = result
        return func

    _current = _bind("GetCurrentProcess", HANDLE)
    _open = _bind("OpenProcess", HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
    _close = _bind("CloseHandle", wt.BOOL, HANDLE)
    _kill = _bind("TerminateProcess", wt.BOOL, HANDLE, wt.UINT)
    _wait = _bind("WaitForSingleObject", wt.DWORD, HANDLE, wt.DWORD)
    _set_ws = _bind("SetProcessWorkingSetSizeEx", wt.BOOL, HANDLE, SIZE_T, SIZE_T, wt.DWORD)
    _memory = _bind("GetProcessMemoryInfo", wt.BOOL, HANDLE, ct.POINTER(_Memory), wt.DWORD,
                    dll=ct.WinDLL("psapi", use_last_error=True))
    _job = _bind("CreateJobObjectW", HANDLE, wt.LPVOID, wt.LPCWSTR)
    _limit = _bind("SetInformationJobObject", wt.BOOL, HANDLE, ct.c_int, wt.LPVOID, wt.DWORD)
    _assign = _bind("AssignProcessToJobObject", wt.BOOL, HANDLE, HANDLE)
    _contains = _bind("IsProcessInJob", wt.BOOL, HANDLE, HANDLE, ct.POINTER(wt.BOOL))
    _terminate = _bind("TerminateJobObject", wt.BOOL, HANDLE, wt.UINT)
    _file = _bind("CreateFileW", HANDLE, wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
                  wt.DWORD, wt.DWORD, HANDLE)
    _info = _bind("GetFileInformationByHandle", wt.BOOL, HANDLE, ct.POINTER(_FileInfo))

    def _checked(value):
        if not value:
            raise ct.WinError(ct.get_last_error())
        return value


def limit_working_set(max_mib: int) -> bool:
    """Return whether Windows enforced the physical working-set cap."""
    if not _WINDOWS:
        return False
    try:
        # QUOTA_LIMITS_HARDWS_MAX_ENABLE. Allow headroom for transient page faults.
        _checked(_set_ws(_current(), 64 * 1024, max_mib * _MIB, 0x4))
    except OSError as exc:
        code = getattr(exc, "winerror", None)
        if code not in (5, 1314):
            raise
        print(f"Warning: worker working-set cap skipped (WinError {code}, restricted token).",
              file=sys.stderr, flush=True)
        return False
    return True


class ProcessMemory(dict):
    """JSON-ready measurements, also accessible as attributes."""

    @property
    def rss_mib(self):
        return self["rss_mib"]

    @property
    def peak_working_set_mib(self):
        return self["peak_working_set_mib"]

    @property
    def private_committed_mib(self):
        return self["private_committed_mib"]


def get_process_memory(pid_or_handle=None) -> ProcessMemory:
    """An integer denotes a PID. A ctypes HANDLE or subprocess handle is borrowed."""
    if _WINDOWS:
        owned = type(pid_or_handle) is int
        if owned:
            handle = _checked(_open(QUERY, False, pid_or_handle))
        elif pid_or_handle is None:
            handle = _current()
        else:
            handle = pid_or_handle
        try:
            info = _Memory(cb=ct.sizeof(_Memory))
            _checked(_memory(handle, ct.byref(info), info.cb))
            return ProcessMemory(rss_mib=info.working_set / _MIB,
                                 peak_working_set_mib=info.peak / _MIB,
                                 private_committed_mib=info.private / _MIB)
        finally:
            if owned:
                _checked(_close(handle))

    import resource

    pid = pid_or_handle or os.getpid()
    try:
        rows = Path(f"/proc/{pid}/status").read_text().splitlines()
        values = {line.split(":")[0]: int(line.split()[1]) / 1024
                  for line in rows if line.startswith(("VmRSS:", "VmHWM:", "RssAnon:"))}
        return ProcessMemory(rss_mib=values["VmRSS"], peak_working_set_mib=values["VmHWM"],
                             private_committed_mib=values.get("RssAnon"))
    except (OSError, KeyError):
        if pid != os.getpid():
            raise ProcessLookupError(pid) from None
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak /= _MIB if sys.platform == "darwin" else 1024
        return ProcessMemory(rss_mib=peak, peak_working_set_mib=peak, private_committed_mib=None)


class ProcessHandle:
    """Pin a Windows process identity until assignment and exit are verified."""

    def __init__(self, pid: int):
        self.pid = pid
        if _WINDOWS:
            self.handle = _checked(_open(QUERY | TERMINATE | SET_QUOTA | SYNCHRONIZE, False, pid))

    def wait(self, milliseconds: int) -> bool:
        if not _WINDOWS:
            # On POSIX the caller reaps its direct Popen child.
            return True
        result = _wait(self.handle, milliseconds)
        if result == 0xffffffff:
            raise ct.WinError(ct.get_last_error())
        return result == 0

    def terminate(self):
        if _WINDOWS and not self.wait(0):
            if not _kill(self.handle, 1) and not self.wait(100):
                raise ct.WinError(ct.get_last_error())

    def close(self):
        if _WINDOWS and self.handle is not None:
            _checked(_close(self.handle))
            self.handle = None


class JobObject:
    """A non-inheritable kill-on-close Windows job. POSIX uses the direct Popen child."""

    def __init__(self):
        self.handle = None
        if _WINDOWS:
            self.handle = _checked(_job(None, None))
            limits = _Extended()
            limits.basic.flags = KILL_ON_JOB_CLOSE
            try:
                _checked(_limit(self.handle, 9, ct.byref(limits), ct.sizeof(limits)))
            except BaseException:
                self.close()
                raise

    def assign_handle(self, handle):
        if _WINDOWS and not _assign(self.handle, handle):
            code = ct.get_last_error()
            raise OSError(code, "Cannot assign worker to Job Object (nested job or access "
                                f"restriction, Win32 {code}): {ct.FormatError(code)}")

    def assign_pid(self, pid: int):
        if _WINDOWS:
            handle = _checked(_open(SET_QUOTA | TERMINATE, False, pid))
            try:
                self.assign_handle(handle)
            finally:
                _checked(_close(handle))

    def is_pid_in_job(self, pid: int) -> bool:
        if not _WINDOWS or self.handle is None:
            return False
        handle = _checked(_open(QUERY, False, pid))
        try:
            result = wt.BOOL()
            _checked(_contains(handle, self.handle, ct.byref(result)))
            return bool(result.value)
        finally:
            _checked(_close(handle))

    def terminate(self, exit_code=1):
        if self.handle is not None:
            _checked(_terminate(self.handle, exit_code))

    def close(self):
        if self.handle is not None:
            _checked(_close(self.handle))
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def open_shared_read(path: Path) -> BinaryIO:
    if not _WINDOWS:
        return path.open("rb")
    # GENERIC_READ, FILE_SHARE_READ | WRITE | DELETE, OPEN_EXISTING, NORMAL
    handle = _file(os.fspath(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == INVALID_HANDLE_VALUE:
        raise ct.WinError(ct.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        _checked(_close(handle))
        raise
    try:
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def get_file_identity(file_obj) -> tuple[int, int, int]:
    if not _WINDOWS:
        stat = os.fstat(file_obj.fileno())
        return stat.st_dev, stat.st_ino, 0
    info = _FileInfo()
    _checked(_info(msvcrt.get_osfhandle(file_obj.fileno()), ct.byref(info)))
    return info.volume, info.high, info.low

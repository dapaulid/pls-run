"""This process and everything it starts: lower their priority, end them all.

Ending only the command we started is not enough: what it started itself (the
workers of a pool, say) would go on.
"""

from __future__ import annotations

import os
import signal
import sys
import time

END_TIMEOUT_S = 5  # longer than that, something cannot be ended
END_INTERVAL_S = 0.02  # new ones may have started meanwhile: look again


# --- Public API ---------------------------------------------------------------


def lower_priority() -> None:
    """For this process; those it starts from now on inherit it."""
    if sys.platform == "win32":
        kernel = _kernel32()
        below_normal = 0x4000
        _check(kernel.SetPriorityClass(kernel.GetCurrentProcess(), below_normal))
    else:
        os.nice(10)


class ProcessTree:
    """Knows what this process starts, also when a parent in between is gone.
    Create it before starting anything."""

    def __init__(self) -> None:
        if sys.platform == "win32":
            # A job: what its processes start belongs to it from the first
            # moment. We join it ourselves, because a command put into it after
            # its start could have started something already.
            kernel = _kernel32()
            self._job = _check(kernel.CreateJobObjectW(None, None))
            _check(kernel.AssignProcessToJobObject(self._job, kernel.GetCurrentProcess()))
        elif sys.platform == "linux":
            # Orphans become children of this process instead of process 1.
            import ctypes

            set_child_subreaper = 36
            ctypes.CDLL(None).prctl(set_child_subreaper, 1, 0, 0, 0)

    def end_children(self) -> bool:
        """Ends everything except this process. False: some would not go."""
        deadline = time.monotonic() + END_TIMEOUT_S
        while pids := self._children():
            if time.monotonic() > deadline:
                return False
            for pid in pids:
                try:
                    # On Windows every signal like this one ends it at once.
                    os.kill(pid, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)
                except OSError:
                    pass  # has ended by itself, or is just about to
            time.sleep(END_INTERVAL_S)
        return True

    def _children(self) -> list[int]:
        pids = _pids_in_job(self._job) if sys.platform == "win32" else _descendants()
        return [pid for pid in pids if pid != os.getpid()]


# --- Internals ----------------------------------------------------------------

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    MAX_PIDS = 4096

    class _PidList(ctypes.Structure):
        """JOBOBJECT_BASIC_PROCESS_ID_LIST"""

        _fields_ = [
            ("assigned", wintypes.DWORD),
            ("count", wintypes.DWORD),
            ("pids", ctypes.c_size_t * MAX_PIDS),
        ]

    def _kernel32() -> ctypes.WinDLL:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        # Handles are pointers; without this ctypes would cut them to an int.
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.QueryInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.LPVOID,
        ]
        return kernel

    def _check(result: int) -> int:
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    def _pids_in_job(job: int) -> list[int]:
        basic_process_id_list = 3
        found = _PidList()
        _check(
            _kernel32().QueryInformationJobObject(
                job, basic_process_id_list, ctypes.byref(found), ctypes.sizeof(found), None
            )
        )
        return list(found.pids[: found.count])


def _descendants() -> list[int]:
    """Children, grandchildren and so on, from /proc."""
    children: dict[int, list[int]] = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as f:
                # "pid (name) state parent ...", and the name may contain ")"
                state, parent = f.read().rpartition(")")[2].split()[:2]
        except OSError:
            continue  # has ended meanwhile
        if state != "Z":  # a zombie has ended, only nobody asked for its exit code
            children.setdefault(int(parent), []).append(int(name))
    found: list[int] = []
    parents = [os.getpid()]
    while parents:
        pids = children.get(parents.pop(), [])
        found += pids
        parents += pids
    return found

"""Running a child program with a hard time limit and no orphans (Windows first).

A plain subprocess.run(timeout=...) is not a real limit on Windows: when the child starts
a grandchild that keeps the output pipe open, reading the pipe waits for the grandchild.
Here every child goes into a Windows Job Object created with "kill on job close", the
wait is bounded, and on timeout (or when the child is done) the whole job is terminated,
so no grandchild survives. On other systems a new process group plays the same role.
"""

import ctypes
import os
import subprocess
import sys
import threading
import time

WIN = sys.platform == "win32"
# Every child program starts with this flag on Windows: under pythonw there is no console,
# so without it Windows opens (and flashes) a new console window for each console child
# such as git, taskkill or powershell. 0 elsewhere, where the flag does not exist.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if WIN else 0

if WIN:
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in
                    ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                     "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class _EXT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _BASIC), ("IoInfo", _IO),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]

    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    _ntdll.NtResumeProcess.restype = ctypes.c_long
    CREATE_SUSPENDED = 0x00000004

    def _new_job():
        job = _k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _EXT()
        info.BasicLimitInformation.LimitFlags = 0x2000          # KILL_ON_JOB_CLOSE
        _k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        return job


def pid_alive(pid):
    """True while the process exists (never sends it a signal)."""
    if WIN:
        h = _k32.OpenProcess(0x1000, False, int(pid))            # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = wintypes.DWORD()
        ok = _k32.GetExitCodeProcess(h, ctypes.byref(code))
        _k32.CloseHandle(h)
        return bool(ok) and code.value == 259                    # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def run_bounded(cmd, stdin_bytes, timeout, cwd=None, env=None, linger_s=2.0):
    """Run cmd, feed stdin, return (returncode or None, stdout, stderr, timed_out).
    Never waits longer than timeout + about 5 s.
    The child and every descendant live in a kill-on-close job and the whole tree is ended
    at the end."""
    flags = 0
    if WIN:
        # Start SUSPENDED, put it in the job, then let it run: it cannot start a grandchild
        # before it is inside the job, so every descendant is covered by the job's kill.
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, cwd=cwd, env=env, creationflags=flags,
                            start_new_session=not WIN)
    job = None
    if WIN:
        job = _new_job()
        if job:
            _k32.AssignProcessToJobObject(job, int(proc._handle))
        # Popen does not hand out the main thread handle, so the whole process is resumed
        # with NtResumeProcess. If that fails the child is ended rather than left frozen.
        if _ntdll.NtResumeProcess(int(proc._handle)) != 0:
            _kill_tree(proc, job)
            raise OSError("could not start the child process")
    out, err = [], []

    def pump(src, dst):
        try:
            for chunk in iter(lambda: src.read(65536), b""):
                dst.append(chunk)
        except (OSError, ValueError):
            pass

    readers = [threading.Thread(target=pump, args=(proc.stdout, out), daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, err), daemon=True)]
    for t in readers:
        t.start()
    try:
        proc.stdin.write(stdin_bytes)
        proc.stdin.close()
    except OSError:
        pass
    deadline = time.monotonic() + timeout
    timed_out = False
    try:
        proc.wait(timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        timed_out = True
    # The child is done (or out of time). Give grandchildren a short moment to release
    # the pipes, then end the whole tree so nothing outlives the call.
    if not timed_out:
        for t in readers:
            t.join(timeout=max(0.0, min(linger_s, deadline - time.monotonic())))
    _kill_tree(proc, job)
    for t in readers:
        t.join(timeout=5)
    for s in (proc.stdout, proc.stderr):
        try:
            s.close()
        except OSError:
            pass
    rc = proc.poll()
    return (None if timed_out else rc), b"".join(out), b"".join(err), timed_out


def _kill_tree(proc, job):
    if WIN:
        if job:
            _k32.TerminateJobObject(job, 1)
            _k32.CloseHandle(job)
        if proc.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=10, creationflags=NO_WINDOW)
    else:
        try:
            os.killpg(proc.pid, 9)
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass

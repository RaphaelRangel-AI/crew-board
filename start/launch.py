"""Start the Crew Board once, wait for it, and open it.

- Idempotent: if a board server already answers on the port, nothing new is started.
- The server runs detached with pythonw (no console window), its output goes to
  data/server.log.
- Opens Microsoft Edge as an app window; if Edge is missing, the default browser opens
  instead.

Usage: pythonw start/launch.py [--port 8765] [--no-browser] [--data-dir PATH]
                               [--no-planner] [--no-rescan] [--wait 30]
start_board.cmd runs this; the Windows logon task runs it too, with the Python that setup saved.
"""

import http.client
import json
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

sys.dont_write_bytecode = True        # never leave __pycache__ folders behind
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server import config, proctools  # noqa: E402

EDGE_PATHS = [
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
]


def _arg(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def info_path(port):
    if port == config.PORT:
        return config.SERVER_INFO_FILE
    return config.SERVER_INFO_FILE.with_name("cos-board-%d.json" % port)


def answering(port, timeout=1.5):
    """True when a board server answers /api/board on 127.0.0.1:port."""
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        c.request("GET", "/api/board", headers={"Host": "127.0.0.1:%d" % port})
        ok = c.getresponse().status == 200
        c.close()
        return ok
    except OSError:
        return False


def our_pid(port):
    """The pid of our board server for this port if it is alive, else None."""
    try:
        info = json.loads(info_path(port).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    pid = info.get("pid")
    return pid if pid and proctools.pid_alive(pid) else None


def running(port):
    return bool(our_pid(port)) and answering(port)


def port_taken(port):
    """True when something already listens on the port."""
    import socket
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        return False
    except OSError:
        return True
    finally:
        s.close()


def notify(msg):
    """pythonw has no console: show a small message box (unless COS_NO_MSGBOX is set)."""
    print(msg)
    if sys.platform == "win32" and not os.environ.get("COS_NO_MSGBOX"):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, "Crew Board", 0x40)
        except Exception:
            pass


def start_server(port, argv):
    exe = config.pythonw()
    if exe is None:
        exe = Path(sys.executable)
        quiet = exe.with_name("pythonw.exe")
        if quiet.exists():
            exe = quiet
    # -B: never leave __pycache__ folders behind.
    cmd = [str(exe), "-B", "-m", "server.main", "--port", str(port)]
    for flag in ("--no-planner", "--no-rescan"):
        if flag in argv:
            cmd.append(flag)
    data_dir = _arg(argv, "--data-dir")
    if data_dir:
        cmd += ["--data-dir", data_dir]
    log_dir = Path(data_dir) if data_dir else Path(config.DATA_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)
    log = open(log_dir / "server.log", "ab")
    flags = 0
    if sys.platform == "win32":
        flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                 | subprocess.CREATE_NO_WINDOW)
    try:
        # Break away from any job of the caller, so closing the caller never ends the board.
        subprocess.Popen(cmd, cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         close_fds=True, creationflags=flags | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0))
    except OSError:
        subprocess.Popen(cmd, cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         close_fds=True, creationflags=flags)
    log.close()


def open_board(port):
    url = "http://127.0.0.1:%d/" % port
    edge = next((p for p in EDGE_PATHS if p.exists()), None)
    if edge:
        subprocess.Popen([str(edge), "--app=%s" % url],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, creationflags=proctools.NO_WINDOW)
        return "edge"
    webbrowser.open(url)
    return "default browser"


def running_identity(port):
    """(version, pid) as the running server reports them, or (None, None) for a server
    without /api/version."""
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        c.request("GET", "/api/version", headers={"Host": "127.0.0.1:%d" % port})
        r = c.getresponse()
        body = r.read()
        c.close()
        if r.status != 200:
            return None, None
        d = json.loads(body)
        return d.get("version"), d.get("pid")
    except (OSError, ValueError, AttributeError):
        return None, None


def command_line(pid):
    """The process command line (Windows), or "" when it cannot be read."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "(Get-CimInstance Win32_Process -Filter 'ProcessId=%d').CommandLine" % int(pid)],
                           capture_output=True, text=True, timeout=20,
                           creationflags=proctools.NO_WINDOW)
        return r.stdout.strip()
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def safe_to_stop(info_pid, server_pid):
    """Only our own board server is ever ended: the pid the SERVER reports must equal the
    pid in our info file, be alive, and run server.main."""
    return (bool(info_pid) and info_pid == server_pid and proctools.pid_alive(info_pid)
            and "server.main" in command_line(info_pid))


def wait_until(test, seconds):
    deadline = time.time() + seconds
    while time.time() < deadline and not test():
        time.sleep(0.3)
    return test()


class LaunchLock:
    """One launcher at a time per port: two double-clicks (or the logon task and a click)
    take turns instead of both starting a server."""

    def __init__(self, port, seconds=90):
        self.path = info_path(port).with_name("cos-launch-%d.lock" % port)
        self.seconds = seconds
        self.fh = None

    def __enter__(self):
        from server import activity
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a+b")
        deadline = time.time() + self.seconds
        while not activity.hook._try_lock(self.fh):
            if time.time() > deadline:
                raise TimeoutError("another launcher is still busy")
            time.sleep(0.1)
        return self

    def __exit__(self, *exc):
        from server import activity
        try:
            activity.hook._unlock(self.fh)
        finally:
            self.fh.close()
        return False


def stop_old(pid, port):
    """End OUR older board server (its pid comes from our own info file) before starting
    the updated one."""
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True,
                   creationflags=proctools.NO_WINDOW)
    wait_until(lambda: not port_taken(port), 15)


def main(argv):
    from server.version import code_version
    port = int(_arg(argv, "--port", config.PORT))
    wait = float(_arg(argv, "--wait", 30))
    want = code_version()
    with LaunchLock(port):
        pid = our_pid(port)
        if pid and not answering(port):
            # Our server is still starting (a second click during start-up): wait for it.
            wait_until(lambda: answering(port, timeout=1.0), wait)
        if pid and answering(port):
            have, server_pid = running_identity(port)
            if have == want:
                print("already running on port %d" % port)
            elif not safe_to_stop(pid, server_pid):
                notify("A board server answers port %d but its record is out of date, so nothing "
                       "was stopped. Close the old board yourself, then start it again." % port)
                return 1
            else:
                print("replacing an older board server (version %s, now %s)" % (have, want))
                stop_old(pid, port)
                pid = None
        if not (pid and answering(port)):
            if port_taken(port):
                notify("Port %d is used by another program, so the board cannot start there. "
                       "Close that program and try again." % port)
                return 1
            start_server(port, argv)
            if not wait_until(lambda: answering(port, timeout=1.0), wait):
                notify("The board did not start within %d seconds. See the file "
                       "data/server.log in this program's folder." % wait)
                return 1
            print("started on port %d" % port)
    if "--no-browser" not in argv:
        print("opened in %s" % open_board(port))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

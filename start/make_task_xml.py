"""Write data/Crew-Board-logon.xml for the user to import in Task Scheduler.

The logon trigger and the principal name the CURRENT user as DOMAIN\\name from the
environment (USERDOMAIN, USERNAME), so the task starts only at their own logon. No SID is
written: Task Scheduler resolves the name when the task is imported. Nothing here creates
the task; setup.cmd registers it only after asking, or the user imports it by hand
(docs/RUN.md). The file is generated per PC, so it lives in data/ and is never shipped.

Usage: python start/make_task_xml.py
"""

import os
import sys
from pathlib import Path
from xml.sax.saxutils import escape

sys.dont_write_bytecode = True        # never leave __pycache__ folders behind
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from server import config  # noqa: E402

OUT = Path(config.DATA_DIR) / "Crew-Board-logon.xml"


def current_user():
    user = os.environ.get("USERNAME") or ""
    domain = os.environ.get("USERDOMAIN") or os.environ.get("COMPUTERNAME") or ""
    return "%s\\%s" % (domain, user) if domain and user else user


def pythonw():
    """The pythonw.exe setup saved ("python" in data/local-settings.json), else the one next
    to this Python. Says so plainly when it has to fall back."""
    saved = config.pythonw()
    if saved:
        return saved
    exe = Path(sys.executable).with_name("pythonw.exe")
    if not exe.exists():
        exe = Path(sys.executable)
    print("note: no saved Python in data/local-settings.json (run setup.cmd); using %s" % exe,
          file=sys.stderr)
    return exe


def build(user=None):
    user = escape(user or current_user())
    launch = escape(str(ROOT / "start" / "launch.py"))
    return """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>Crew Board</Author>
    <Description>Opens the Crew Board at logon (runs start\\launch.py with pythonw, so no console window). Safe to run twice: it starts the board server only once.</Description>
    <URI>\\Crew Board logon</URI>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <Delay>PT30S</Delay>
      <UserId>%(user)s</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>%(user)s</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>"%(pyw)s"</Command>
      <Arguments>"%(launch)s"</Arguments>
      <WorkingDirectory>%(root)s</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
""" % {"user": user, "pyw": escape(str(pythonw())), "launch": launch, "root": escape(str(ROOT))}


def write(path=None):
    path = Path(path or OUT)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-16", newline="\r\n") as f:
        f.write(build())
    return path


def main():
    print("wrote", write(), "for", current_user())


if __name__ == "__main__":
    main()

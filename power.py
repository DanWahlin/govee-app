"""Keep the computer awake while a show plays."""
import logging
import shutil
import subprocess
import sys

log = logging.getLogger("shows")

# ES_CONTINUOUS | ES_SYSTEM_REQUIRED keeps Windows awake until this process ends.
WINDOWS_LOCK = """
import ctypes, signal, sys
signal.signal(signal.SIGINT, signal.SIG_IGN)
if not ctypes.windll.kernel32.SetThreadExecutionState(0x80000001):
    sys.exit(1)
sys.stdin.read()
"""


def inhibit_command(platform=sys.platform, which=shutil.which):
    """Return a command that blocks sleep until its standard input closes, or None."""
    if platform == "darwin" and which("caffeinate"):
        return ["caffeinate", "-i"]
    if platform.startswith("linux") and which("systemd-inhibit"):
        # cat exits when the app closes its standard input, so no child process stays behind.
        return ["systemd-inhibit", "--what=sleep:idle", "--mode=block", "--who=Govee Light Shows",
                "--why=A light show is playing", "cat"]
    if platform == "win32":
        return [sys.executable, "-c", WINDOWS_LOCK]
    return None


class SleepInhibitor:
    """Holds one sleep lock while any show plays. A failure is logged one time and never stops a show."""

    def __init__(self, command=inhibit_command):
        self.command = command
        self.process = None
        self.unavailable = False

    def hold(self, active):
        if self.process is not None and self.process.poll() is not None:
            log.warning("The sleep lock stopped (exit code %s). The computer can sleep during shows.",
                        self.process.returncode)
            self.process.stdin.close()
            self.process = None
            self.unavailable = True
        if active and self.process is None and not self.unavailable:
            self._acquire()
        elif not active and self.process is not None:
            self._release()

    def _acquire(self):
        command = self.command()
        if command is None:
            log.warning("This computer has no supported sleep lock. The computer can sleep during shows.")
            self.unavailable = True
            return
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        except OSError as err:
            log.warning("Can't prevent sleep: %s. The computer can sleep during shows.", err)
            self.unavailable = True

    def _release(self):
        process, self.process = self.process, None
        process.stdin.close()
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

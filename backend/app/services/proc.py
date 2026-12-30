"""Starting and stopping helper programs together with everything they start.

yt-dlp hands live streams and some formats to ffmpeg. Killing only yt-dlp leaves
that ffmpeg running: it keeps downloading and holds our output pipe open, so the
download never ends. Every program therefore gets a process group of its own.
"""
import asyncio
import os
import signal
import subprocess

# Passed to create_subprocess_exec.
GROUP: dict = {} if os.name == "nt" else {"start_new_session": True}


def kill_tree(proc: asyncio.subprocess.Process) -> None:
    """Kills a program started with GROUP and all its children."""
    if proc.returncode is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass

# SPDX-License-Identifier: GPL-3.0-or-later
"""One serialized, checkpoint-specific hidden GUI per MCP service."""
import atexit
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from contextlib import contextmanager
from functools import partial
from transport import HOME, WRITE, call
from pool import free_mb

class ReviewPool:
    def __init__(self, idle=60):
        self.lock = threading.RLock()
        self.idle = idle
        self.child = self.temp = self.timer = self.key = None

    def close(self, owner=None):
        with self.lock:
            if owner is not None and self.timer is not owner:
                return
            if self.timer:
                self.timer.cancel()
                self.timer = None
            if self.child and self.child.poll() is None:
                (self.work/"finish").touch()
                try:
                    self.child.wait(5)
                except subprocess.TimeoutExpired:
                    self.child.kill()
                    self.child.wait()
            self.child = self.key = None
            if self.temp:
                self.temp.cleanup()
                self.temp = None

    def launch(self, src, binary):
        self.temp = tempfile.TemporaryDirectory(prefix="s23-", ignore_cleanup_errors=True)
        self.work = Path(self.temp.name)
        env = dict(os.environ, LOCALAPPDATA=str(self.work), BW_REVIEW=str(self.work))
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        log = self.work/"review.log"
        with log.open("wb") as out:
            self.child = subprocess.Popen(
                [binary, "--factory-startup", "--disable-autoexec", src,
                 "--python-exit-code", "1", "--python", WRITE/"review.py"],
                env=env, startupinfo=startup, stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT)
        active = self.work/"BlenderWrite"/HOME.name/"active.json"
        deadline = time.monotonic()+65
        while not active.exists():
            if self.child.poll() is not None or time.monotonic()>deadline:
                raise RuntimeError("Review startup failed. "+log.read_bytes()[-1200:].decode(errors="replace"))
            time.sleep(.08)
        self.send = partial(call, locator=active)

    @contextmanager
    def lease(self, src, binary):
        with self.lock:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            src = Path(src).resolve(strict=True)
            stat = src.stat()
            key = (src, stat.st_size, stat.st_mtime_ns, str(binary))
            try:
                cold = not self.child or self.child.poll() is not None or self.key != key
                if cold:
                    self.close()
                    self.launch(src, binary)
                    self.key = key
                info = self.send("sight","status")
                if info["pid"]!=self.child.pid or Path(info["file"]).resolve()!=src:
                    raise RuntimeError("Checkpoint identity mismatch")
                self.send.pid = self.child.pid
                self.send.reused = not cold
                yield self.send
            except BaseException:
                self.close()
                raise
            if free_mb()<3000:
                self.close()
            else:
                timer = threading.Timer(self.idle, lambda: self.close(timer))
                timer.daemon = True
                self.timer = timer
                timer.start()

_pool = ReviewPool()
review = _pool.lease
atexit.register(_pool.close)

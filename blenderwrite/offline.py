# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile,subprocess,time,os
from pathlib import Path
from transport import HOME,WRITE,call
from contextlib import contextmanager

@contextmanager
def review(src,binary):
    with tempfile.TemporaryDirectory(prefix="s22-") as tmp:
        work=Path(tmp)
        env=dict(os.environ,LOCALAPPDATA=str(work),BW_REVIEW=str(work))
        startup=subprocess.STARTUPINFO()
        startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
        with (work/"review.log").open("wb") as out:
            proc=subprocess.Popen([binary,"--factory-startup","--disable-autoexec",src,
                                   "--python-exit-code","1","--python",WRITE/"review.py"],
                                   env=env,startupinfo=startup,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT)
            try:
                active=work/"BlenderWrite"/HOME.name/"active.json"
                end=time.monotonic()+65
                while not active.exists():
                    if proc.poll() is not None or time.monotonic()>end:
                        raise RuntimeError((work/"review.log").read_bytes()[-1700:].decode(errors="replace"))
                    time.sleep(.08)
                from functools import partial
                offline=partial(call,locator=active)
                info=offline("sight","status")
                if info["pid"]!=proc.pid or Path(info["file"]).resolve()!=src.resolve():raise ValueError("Wrong checkpoint")
                yield offline
            finally:
                (work/"finish").touch()
                try:proc.wait(8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()

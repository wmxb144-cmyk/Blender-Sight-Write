# SPDX-License-Identifier: GPL-3.0-or-later
"""One reusable headless worker per Write service. Reload file for isolation."""
import atexit,json,os,subprocess,tempfile,time,threading,shutil,ctypes
from pathlib import Path
BASE=Path(__file__).resolve().parent
mutex=threading.RLock()
proc=None
home=None

def free_mb():
    class Status(ctypes.Structure):
        _fields_=[('length',ctypes.c_uint32),('load',ctypes.c_uint32),('total',ctypes.c_uint64),('free',ctypes.c_uint64),('rest',ctypes.c_uint64*5)]
    s=Status()
    s.length=ctypes.sizeof(s)
    return s.free//1048576 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else 99999

def stop():
    global proc,home
    with mutex:
        if proc and proc.poll() is None:
            (home/'stop').touch()
            try:proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        if home:shutil.rmtree(home,ignore_errors=True)
        proc=home=None

atexit.register(stop)

def submit(binary,folder,timeout,*,isolate=False):
    global proc,home
    with mutex:
        if proc is None or proc.poll() is not None or (home/'closing').exists():
            stop()
            home=Path(tempfile.mkdtemp(prefix='bw2-'))
            with (home/'output.log').open('wb') as out:
                proc=subprocess.Popen([str(binary),'--background','--factory-startup','--disable-autoexec','--python-exit-code','1','--python',str(BASE/'daemon.py'),'--',str(home)],stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
        pid=proc.pid
        pending=home/'pending'
        pending.write_text(str(folder.resolve()),encoding='utf8')
        pending.replace(home/'job')
        end=time.monotonic()+timeout
        try:
            while not (folder/'answer.json').exists():
                if proc.poll() is not None:
                    raise RuntimeError("Worker exited "+(home/'output.log').read_bytes()[-1200:].decode(errors='replace'))
                if time.monotonic()>end:raise TimeoutError("Worker timed out")
                time.sleep(.045)
            for attempt in range(30):
                try:
                    r=json.loads((folder/'answer.json').read_bytes())
                    break
                except PermissionError:time.sleep(.04)
            else:raise RuntimeError("Response locked")
            if not r["ok"]:raise RuntimeError(r["error"])
            return r["data"]
        except BaseException:
            stop()
            raise
        finally:
            (folder/'blender.log').write_text(f"Background PID {pid}\n")
            if isolate or free_mb()<3000:stop()

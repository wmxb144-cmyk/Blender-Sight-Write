# SPDX-License-Identifier: GPL-3.0-or-later
import os, shutil
from pathlib import Path

def blender_binary():
    override=os.getenv("BW_BLENDER") or shutil.which("blender")
    if override:
        path=Path(override).expanduser()
        if path.is_file():return path.resolve()
        raise FileNotFoundError("Invalid BW_BLENDER")
    # Some stdio clients forward a restricted set of environment variables.
    program_files=os.getenv("ProgramFiles")
    if not program_files and os.name=="nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r"SOFTWARE\Microsoft\Windows\CurrentVersion") as key:
                program_files=winreg.QueryValueEx(key,"ProgramFilesDir")[0]
        except OSError:
            pass
    if program_files:
        candidates=(Path(program_files)/"Blender Foundation").glob("Blender */blender.exe")
        for file in sorted(candidates, reverse=True):
            if file.is_file():return file
    raise FileNotFoundError("Set BW_BLENDER to your Blender executable")

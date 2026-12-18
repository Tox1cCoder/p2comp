# PyInstaller spec for the portable app. Run through build.ps1, not directly.
# -*- mode: python -*-
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                 VarFileInfo, VarStruct, VSVersionInfo)

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"
ICON = str(SRC / "poe2c" / "ui" / "app.ico")
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def version_info(internal_name: str, description: str) -> VSVersionInfo:
    parts = tuple(int(p) for p in (VERSION.split(".") + ["0"] * 4)[:4])
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=parts, prodvers=parts),
        kids=[
            StringFileInfo([StringTable("040904B0", [
                StringStruct("FileDescription", description),
                StringStruct("FileVersion", VERSION),
                StringStruct("InternalName", internal_name),
                StringStruct("OriginalFilename", internal_name + ".exe"),
                StringStruct("ProductName", "PoE2 Companion"),
                StringStruct("ProductVersion", VERSION),
            ])]),
            VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
        ],
    )


COMMON = dict(
    hookspath=[str(ROOT / "packaging" / "hooks")],  # see the comments in those hooks
    pathex=[str(SRC)],
    datas=[(str(SRC / "poe2c" / "ui"), "poe2c/ui"), (str(SRC / "poe2c" / "lua"), "poe2c/lua"),
           (str(SRC / "poe2c" / "campaign_data"), "poe2c/campaign_data"),  # versioned campaign catalog (JSON)
           (str(ROOT / "tools" / "patches"), "poe2c/patches")],  # the PoB patch, for Settings → Vá PoB
    excludes=["tkinter", "_tkinter", "test", "idlelib", "turtledemo", "pydoc_data", "lib2to3", "pytest"],
    optimize=1,  # keeps docstrings: the MCP tool descriptions are docstrings
)

# Two analyses so the window's exe carries only what the window imports (no MCP / pydantic).
a_gui = Analysis([str(ROOT / "packaging" / "gui.py")], **COMMON)
a_cli = Analysis([str(ROOT / "packaging" / "cli.py")], hiddenimports=collect_submodules("poe2c"), **COMMON)

gui = EXE(
    PYZ(a_gui.pure), a_gui.scripts, [], exclude_binaries=True, name="PoE2Companion", icon=ICON,
    console=False, version=version_info("PoE2Companion", "PoE2 Companion"), upx=False,
)
cli = EXE(
    PYZ(a_cli.pure), a_cli.scripts, [], exclude_binaries=True, name="poe2c", icon=ICON, console=True,
    version=version_info("poe2c", "PoE2 Companion command line and MCP server"), upx=False,
)
# The CLI's analysis is a superset (its `app` command opens the window too), so its files serve both.
COLLECT(gui, cli, a_cli.binaries, a_cli.datas, a_gui.binaries, a_gui.datas, name="PoE2Companion", upx=False)

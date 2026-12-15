"""Path of Building calculation worker: one separate process running PoB's Lua engine.

Started by evaluator.py, never on its own, and it ends when its stdin closes. It loads LuaJIT from
the Path of Building (PoE2) install (`lua51.dll`, the runtime PoB itself uses) through ctypes, runs
`lua/pob_headless.lua`, and answers one JSON request per line on stdin with one JSON line on stdout.

Lua output goes to stderr: the protocol uses a private copy of stdout, so a stray write from native
code cannot corrupt it. PoB's folder is only read; its user folder points to a temporary directory
that is removed when the worker exits.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import tempfile
import threading
from importlib import resources
from pathlib import Path
from typing import Any, TextIO

LUA_GLOBALSINDEX = -10002
STACK_BYTES = 64 * 1024 * 1024  # PoB recurses deeply (tree paths, mod parsing); the default 1 MB is not enough


class LuaError(RuntimeError):
    pass


class Lua:
    """The few LuaJIT C API calls needed to run a script and call one function with a string."""

    def __init__(self, dll: Path):
        if hasattr(os, "add_dll_directory"):
            self._dll_dir = os.add_dll_directory(str(dll.parent))
        lib = ctypes.CDLL(str(dll))
        p, i, s = ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t
        lib.luaL_newstate.restype = p
        lib.luaL_openlibs.argtypes = [p]
        lib.luaL_loadbuffer.argtypes = [p, ctypes.c_char_p, s, ctypes.c_char_p]
        lib.luaL_loadbuffer.restype = i
        lib.lua_pcall.argtypes = [p, i, i, i]
        lib.lua_pcall.restype = i
        lib.lua_tolstring.argtypes = [p, i, ctypes.POINTER(s)]
        lib.lua_tolstring.restype = ctypes.c_void_p
        lib.lua_settop.argtypes = [p, i]
        lib.lua_getfield.argtypes = [p, i, ctypes.c_char_p]
        lib.lua_pushlstring.argtypes = [p, ctypes.c_char_p, s]
        lib.lua_close.argtypes = [p]
        self.lib = lib
        self.L = lib.luaL_newstate()
        if not self.L:
            raise LuaError("LuaJIT could not create a state")
        lib.luaL_openlibs(self.L)

    def _string(self, idx: int) -> str:
        size = ctypes.c_size_t()
        ptr = self.lib.lua_tolstring(self.L, idx, ctypes.byref(size))
        return ctypes.string_at(ptr, size.value).decode("utf-8", "replace") if ptr else ""

    def _check(self, rc: int) -> None:
        if rc != 0:
            msg = self._string(-1)
            self.lib.lua_settop(self.L, 0)
            raise LuaError(msg or f"Lua error {rc}")

    def run(self, code: bytes, name: str, *args: str) -> None:
        self._check(self.lib.luaL_loadbuffer(self.L, code, len(code), ("@" + name).encode()))
        for a in args:
            data = a.encode("utf-8")
            self.lib.lua_pushlstring(self.L, data, len(data))
        self._check(self.lib.lua_pcall(self.L, len(args), 0, 0))

    def call(self, func: str, arg: str) -> str:
        self.lib.lua_getfield(self.L, LUA_GLOBALSINDEX, func.encode())
        data = arg.encode("utf-8")
        self.lib.lua_pushlstring(self.L, data, len(data))
        self._check(self.lib.lua_pcall(self.L, 1, 1, 0))
        out = self._string(-1)
        self.lib.lua_settop(self.L, 0)
        return out

    def close(self) -> None:
        if self.L:
            self.lib.lua_close(self.L)
            self.L = None


def headless_script() -> bytes:
    local = Path(__file__).with_name("lua") / "pob_headless.lua"  # also works when run as a plain script
    if local.is_file():
        return local.read_bytes()
    return (resources.files("poe2c") / "lua" / "pob_headless.lua").read_bytes()


def _serve(pob_dir: Path, inp: TextIO, out: TextIO, user_dir: Path | None = None) -> int:
    # The app passes a folder it created and removes itself (also when it has to kill this process);
    # run by hand, the worker makes its own. Never delete a directory supplied on the command line.
    owns_folder = user_dir is None
    if user_dir is None:
        user_dir = Path(tempfile.mkdtemp(prefix="poe2c-pob-"))
    else:
        user_dir.mkdir(parents=True, exist_ok=True)
    lua = None
    try:
        try:
            lua = Lua(pob_dir / "lua51.dll")
            lua.run(headless_script(), "pob_headless.lua", str(pob_dir), str(user_dir))
            ready: dict[str, Any] = json.loads(lua.call("poe2c_handle", '{"cmd":"info"}'))
        except (OSError, LuaError, ValueError) as e:
            ready = {"ok": False, "error": f"Path of Building engine did not start: {e}"}
        out.write(json.dumps({"ready": ready}) + "\n")
        out.flush()
        if not ready.get("ok") or ready.get("init_error"):
            return 2
        for line in inp:
            line = line.strip()
            if not line:
                continue
            try:
                reply = lua.call("poe2c_handle", line)
            except LuaError as e:
                reply = json.dumps({"ok": False, "error": str(e)})
            out.write(reply + "\n")
            out.flush()
        return 0
    finally:
        if lua is not None:
            lua.close()
        if owns_folder:
            shutil.rmtree(user_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) not in (1, 2):
        print("usage: pobworker <Path of Building (PoE2) folder> [<private user folder>]", file=sys.stderr)
        return 2
    pob_dir = Path(args[0]).resolve()
    user_dir = Path(args[1]).resolve() if len(args) == 2 else None

    # Keep the protocol on a private handle; anything native code prints lands on stderr.
    proto_fd = os.dup(1)
    os.dup2(2, 1)
    out = os.fdopen(proto_fd, "w", encoding="utf-8", newline="\n")
    inp = sys.stdin if sys.stdin is not None else open(os.devnull, encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8") if hasattr(sys.stdin, "reconfigure") else None

    result: list[int] = [1]

    def target() -> None:
        result[0] = _serve(pob_dir, inp, out, user_dir)

    threading.stack_size(STACK_BYTES)
    t = threading.Thread(target=target, name="pob-lua", daemon=True)
    t.start()
    t.join()
    out.close()
    return result[0]


if __name__ == "__main__":
    raise SystemExit(main())

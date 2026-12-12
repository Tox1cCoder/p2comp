# Replaces pyinstaller-hooks-contrib's hook, which asks for pycparser.lextab / yacctab.
# pycparser 2.22+ no longer ships those generated tables, so the build warned that they were missing.
# pycparser is only here through cffi / cryptography (needed by the MCP library), which do not
# parse C declarations at run time.
hiddenimports = []

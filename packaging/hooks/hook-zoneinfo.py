# Replaces pyinstaller-hooks-contrib's hook, which adds the `tzdata` package on Windows.
# The app only uses UTC (datetime.timezone.utc); zoneinfo is imported by pydantic but only used for
# ZoneInfo-typed fields, which none of the MCP models have. Leaving tzdata out avoids a warning
# (it is not installed) and about 1.5 MB if it were.
hiddenimports = []

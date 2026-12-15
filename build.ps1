<#
Builds the portable app into dist\:
  PoE2Companion.exe   the window (no console)
  poe2c.exe           command line + MCP server for Claude Code
  _internal\          Python runtime and libraries shared by both

  .\build.ps1          build
  .\build.ps1 -Test    build, then run the test suite on the built app

PyInstaller's work files live in %LOCALAPPDATA%\poe2c-BuildCache (outside the project, removed by
`poe2c clean`). Run from source with `uv sync` done first.
#>
param(
    [switch]$Test,
    [string]$OutputDirectory = (Join-Path $PSScriptRoot 'dist')
)
$ErrorActionPreference = 'Stop'
$workspace = $PSScriptRoot
$python = Join-Path $workspace '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'No .venv found: run "uv sync" first.' }
& $python -c 'import PyInstaller' 2>$null
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller is missing: run "uv sync" (it is in the dev group).' }

$cache = Join-Path $env:LOCALAPPDATA 'poe2c-BuildCache'
$output = [IO.Path]::GetFullPath($OutputDirectory)

# The built exes cannot be replaced while they run (the window, or Claude Code using dist\poe2c.exe mcp).
$running = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($output + '\', [StringComparison]::OrdinalIgnoreCase) })
if ($running.Count) { throw ('Close these first: ' + (($running | ForEach-Object { $_.Path }) -join ', ')) }

$started = Get-Date
& $python -m PyInstaller --noconfirm --log-level WARN `
    --distpath (Join-Path $cache 'dist') --workpath (Join-Path $cache 'work') `
    (Join-Path $workspace 'packaging\poe2c.spec')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
$built = Join-Path $cache 'dist\PoE2Companion'

# Replace dist\ only if it is ours (empty, or holding a previous build).
if (Test-Path -LiteralPath $output) {
    $existing = @(Get-ChildItem -LiteralPath $output -Force)
    if ($existing.Count -and !(Test-Path -LiteralPath (Join-Path $output 'PoE2Companion.exe'))) {
        throw ($output + ' has other files in it; pass -OutputDirectory to build elsewhere.')
    }
    $existing | Remove-Item -Recurse -Force
} else {
    New-Item -ItemType Directory -Path $output | Out-Null
}
Get-ChildItem -LiteralPath $built -Force | Copy-Item -Destination $output -Recurse -Force
Remove-Item -LiteralPath $built -Recurse -Force

$size = (Get-ChildItem -LiteralPath $output -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host ('Built {0} in {1:N0}s. Portable app size: {2:N1} MB.' -f (Join-Path $output 'PoE2Companion.exe'), ((Get-Date) - $started).TotalSeconds, ($size / 1MB))

if ($Test) {
    $cli = Join-Path $output 'poe2c.exe'
    & $cli builds | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'poe2c.exe builds failed.' }
    & $cli gamedata status | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'poe2c.exe gamedata status failed.' }
    Write-Host 'Command line: ok'

    $report = Join-Path $cache 'self-test.json'
    Remove-Item -LiteralPath $report -ErrorAction SilentlyContinue
    $process = Start-Process -FilePath (Join-Path $output 'PoE2Companion.exe') -ArgumentList @('--self-test', ('"' + $report + '"')) -PassThru
    if (!$process.WaitForExit(180000)) { $process.Kill(); throw 'Window self-test timed out.' }
    if (!(Test-Path -LiteralPath $report)) { throw 'Window self-test wrote no report.' }
    Get-Content -LiteralPath $report -Encoding UTF8
    if ($process.ExitCode -ne 0) { throw 'Window self-test failed.' }
    Write-Host 'Window: ok'
}

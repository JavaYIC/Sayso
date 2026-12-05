param([string]$Python = 'python')

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pythonExe = (Get-Command $Python -CommandType Application).Source
$tests = @(Get-ChildItem -LiteralPath (Join-Path $root 'tests') -Filter 'test_*.py' -File)
if (-not $tests) {
    throw 'No Python tests found.'
}

foreach ($test in $tests) {
    & $pythonExe -B -X utf8 $test.FullName
    if ($LASTEXITCODE -ne 0) {
        throw "Test failed: $($test.Name)"
    }
}

param(
    [string]$Python = 'python',
    [string]$WindowsSdkMetadata
)

$ErrorActionPreference = 'Stop'

if ($env:OS -ne 'Windows_NT') {
    throw 'Build Sayso on Windows with x64 Python and the Windows SDK.'
}

$root = Split-Path -Parent $PSScriptRoot
$source = Join-Path $root 'src/sayso'
$nativeSource = Join-Path $source 'native'
$build = Join-Path $root 'build'
$nativeOutput = Join-Path $build 'native'
$dist = Join-Path $root 'dist'
$pythonExe = (Get-Command $Python -CommandType Application).Source
$version = (Get-Content -LiteralPath (Join-Path $root 'VERSION') -Raw).Trim()

$versionMatch = [regex]::Match($version, '^(0|[1-9][0-9]{0,4})\.([0-9])$')
if (-not $versionMatch.Success -or [int]$versionMatch.Groups[1].Value -gt 65535) {
    throw 'VERSION must be a Windows-compatible release number with one decimal digit (for example, 1.0).'
}
$major = [int]$versionMatch.Groups[1].Value
$minor = [int]$versionMatch.Groups[2].Value
$fileVersion = "${version}.0"
$releaseHeading = '(?m)^## ' + [regex]::Escape($version) + '(?:[ \t]+-[ \t]+[0-9]{4}-[0-9]{2}-[0-9]{2})?[ \t]*\r?$'
$changelog = Get-Content -LiteralPath (Join-Path $root 'CHANGELOG.md') -Raw -Encoding UTF8
if ($changelog -notmatch $releaseHeading) {
    throw "Add a level-two heading for release $version to CHANGELOG.md before building."
}

& $pythonExe -B -c "import platform, sys; assert sys.platform == 'win32' and platform.machine().upper() in ('AMD64', 'X86_64'), 'Use x64 Python for Windows'; import PyInstaller, webview"
if ($LASTEXITCODE -ne 0) {
    throw 'Install the build dependencies from requirements-build.txt in x64 Python.'
}

$framework = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319'
$compiler = Join-Path $framework 'csc.exe'
$wpf = Join-Path $framework 'WPF'
$assemblies = Join-Path $env:WINDIR 'Microsoft.NET/assembly/GAC_MSIL'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw 'The x64 .NET Framework compiler was not found. Install or enable .NET Framework 4.8.'
}

if (-not $WindowsSdkMetadata) {
    $sdkRoot = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits/10/UnionMetadata'
    if (Test-Path -LiteralPath $sdkRoot -PathType Container) {
        $WindowsSdkMetadata = Get-ChildItem -LiteralPath $sdkRoot -Directory |
            Where-Object { $_.Name -match '^10\.[0-9]+\.[0-9]+\.[0-9]+$' } |
            Sort-Object { [version]$_.Name } -Descending |
            ForEach-Object { Join-Path $_.FullName 'Windows.winmd' } |
            Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
            Select-Object -First 1
    }
}
if (-not $WindowsSdkMetadata -or -not (Test-Path -LiteralPath $WindowsSdkMetadata -PathType Leaf)) {
    throw 'Windows.winmd was not found. Install the Windows 10 or Windows 11 SDK, or pass -WindowsSdkMetadata.'
}
$WindowsSdkMetadata = (Resolve-Path -LiteralPath $WindowsSdkMetadata).Path

New-Item -ItemType Directory -Path $nativeOutput -Force | Out-Null

$nativeReferences = @(
    '/r:System.Drawing.dll'
    '/r:System.Windows.Forms.dll'
    '/r:Accessibility.dll'
    "/r:$wpf/WindowsBase.dll"
    "/r:$wpf/UIAutomationTypes.dll"
    "/r:$wpf/UIAutomationClient.dll"
)
$winrtReferences = @(
    "/r:$WindowsSdkMetadata"
    "/r:$framework/System.Runtime.WindowsRuntime.dll"
    "/r:$assemblies/System.Runtime/v4.0_4.0.0.0__b03f5f7f11d50a3a/System.Runtime.dll"
    "/r:$assemblies/System.Runtime.InteropServices.WindowsRuntime/v4.0_4.0.0.0__b03f5f7f11d50a3a/System.Runtime.InteropServices.WindowsRuntime.dll"
)
$contextSources = @('ChatContext.cs', 'FocusedInput.cs', 'ResultAction.cs') |
    ForEach-Object { Join-Path $nativeSource $_ }
& $compiler /nologo /target:exe /optimize+ /warnaserror+ "/out:$nativeOutput/ChatContext.exe" @nativeReferences `
    @winrtReferences @contextSources
if ($LASTEXITCODE -ne 0) {
    throw 'Building the Windows context helper failed.'
}

$overlaySources = @(
    'FocusedInput.cs', 'ResultAction.cs', 'VoiceOverlay.cs', 'ReplyModePicker.cs',
    'ReplyModeConfirmation.cs', 'SelectedText.cs', 'SelectionTranslation.cs', 'DictationMediaPause.cs',
    'DictationCorrection.cs', 'DictationCorrectionWatch.cs'
) | ForEach-Object { Join-Path $nativeSource $_ }
$brandImage = Join-Path $source 'web/icons/brand.png'
& $compiler /nologo /target:library /optimize+ /warnaserror+ "/out:$nativeOutput/VoiceOverlay.dll" @nativeReferences `
    @winrtReferences `
    "/r:$assemblies/System.Speech/v4.0_4.0.0.0__31bf3856ad364e35/System.Speech.dll" `
    "/resource:$brandImage,brand.png" @overlaySources
if ($LASTEXITCODE -ne 0) {
    throw 'Building the Windows overlay failed.'
}

$versionResource = @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($major, $minor, 0, 0), prodvers=($major, $minor, 0, 0),
    mask=0x3F, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('080404b0', [
    StringStruct('FileDescription', 'Sayso'),
    StringStruct('ProductName', 'Sayso'),
    StringStruct('FileVersion', '$fileVersion'),
    StringStruct('ProductVersion', '$fileVersion'),
    StringStruct('OriginalFilename', 'Sayso.exe')
  ])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])]
)
"@
Set-Content -LiteralPath (Join-Path $build 'windows-version.txt') -Value $versionResource -Encoding ASCII

$spec = Join-Path $PSScriptRoot 'sayso.spec'
& $pythonExe -B -m PyInstaller --noconfirm --distpath $dist --workpath (Join-Path $build 'pyinstaller') $spec
if ($LASTEXITCODE -ne 0) {
    throw 'Packaging Sayso.exe failed.'
}

$executable = Get-Item -LiteralPath (Join-Path $dist 'Sayso.exe')
if ($executable.VersionInfo.ProductVersion -ne $fileVersion) {
    throw "Sayso.exe has an unexpected product version. Expected $fileVersion."
}
$hash = Get-FileHash -LiteralPath $executable.FullName -Algorithm SHA256
$manifest = Join-Path $dist 'Sayso.update.json'
if (Test-Path -LiteralPath $manifest -PathType Leaf) {
    try {
        $existing = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json -ErrorAction Stop
        if ($existing.release.sha256 -ne $hash.Hash) {
            Write-Warning 'Sayso.update.json belongs to a different build. Sign this executable before publishing.'
        }
    } catch {
        Write-Warning 'Could not verify Sayso.update.json. Sign this executable before publishing.'
    }
}
$hash

# Run with Windows PowerShell 5.1 after building. No desktop capture or external requests.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$binary = Join-Path $PSScriptRoot '../build/native/ChatContext.exe'
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $binary).Path)
$context = $assembly.GetType('ChatContext', $true)
$private = [Reflection.BindingFlags]'Static,NonPublic'
$panelMethod = $context.GetMethod('Panel', $private)
$selectMethod = $context.GetMethod('Select', $private)
$lineType = $assembly.GetType('ChatContext+Block', $true)
$lineList = [Collections.Generic.List[int]].GetGenericTypeDefinition().MakeGenericType($lineType)
$rows = [Activator]::CreateInstance($lineList)

function Add-SampleLine([int]$X, [int]$Y, [int]$Width, [string]$Value) {
    $line = [Activator]::CreateInstance($lineType)
    $line.Box = [Drawing.Rectangle]::new($X, $Y, $Width, 16)
    $line.Text = $Value
    $rows.Add($line)
}

function Get-SampleBlock([int]$X, [int]$Y, [bool]$Mouse) {
    $selectMethod.Invoke($null, [object[]]@($rows, [Drawing.Point]::new($X, $Y), 800, $Mouse))
}

# Both compact and split translation toolbars must stay outside the selected post.
# Keep the script ASCII so the fixtures are independent of the Windows console encoding.
$translated = [regex]::Unescape('\u7ffb\u8bd1\u81ea\u65e5\u8bed')
$original = [regex]::Unescape('\u663e\u793a\u539f\u6587')
$footer = [regex]::Unescape('\u8bc4\u4ef7\u6b64\u7ffb\u8bd1')
foreach ($split in $true, $false) {
    $rows.Clear()
    Add-SampleLine 100 0 195 '@writer 5h'
    if ($split) {
        Add-SampleLine 100 20 94 $translated
        Add-SampleLine 198 20 72 $original
    } else {
        Add-SampleLine 100 20 178 "O $translated $original"
    }
    Add-SampleLine 100 42 254 'First'
    Add-SampleLine 100 78 327 'Second'
    Add-SampleLine 100 114 223 'Third'
    Add-SampleLine 100 141 95 "$footer :"
    Add-SampleLine 520 78 80 'Sidebar'
    $post = Get-SampleBlock 160 81 $true
    if ($post.Text -ne "First`n`nSecond`n`nThird" -or $post.Box.Top -ne 42 -or $post.Box.Bottom -ne 130) {
        throw 'Mouse must expand the whole post without including neighboring text or translation controls.'
    }
}
$rows.Clear()
Add-SampleLine 65 10 200 'Older'
Add-SampleLine 65 44 190 'Latest'
Add-SampleLine 65 68 40 '12:30'
Add-SampleLine 65 120 200 'Below'
$nearest = Get-SampleBlock 72 92 $false
if ($nearest.Text -ne 'Latest') { throw 'The caret must choose the closest message above the input.' }
if ($null -ne (Get-SampleBlock 740 12 $true)) { throw 'Distant text must not be selected.' }

$english = $context.GetField('english', $private)
$dark = $context.GetField('dark', $private)
foreach ($dpi in 96, 120, 144, 192) {
    foreach ($night in $false, $true) {
        foreach ($en in $false, $true) {
            $english.SetValue($null, $en)
            $dark.SetValue($null, $night)
            $screen = [Drawing.Rectangle]::new(-1920, -100, 1920, 1080)
            $area = [Drawing.Rectangle]::new(-1200, 560, 1100, 350)
            [object[]]$options = @($area, $screen, ('Text ' * 100), $null, [uint32]$dpi, $null)
            $form = $panelMethod.Invoke($null, $options)
            try {
                if (-not $screen.Contains($form.Bounds)) { throw 'Reply panel outside work area.' }
                $buttons = @($form.Controls | Where-Object { $_ -is [Windows.Forms.Button] })
                if ($buttons.Count -ne 2 -or ($buttons | Where-Object { $_.Enabled })) {
                    throw 'Both actions must wait for a real reply.'
                }
                $reply = $options[5]
                $reply.Text = 'Wednesday works.'
                $reply.Tag.Invoke($reply.Text)
                foreach ($button in $buttons) {
                    if (-not $button.Enabled -or -not $form.ClientRectangle.Contains($button.Bounds)) {
                        throw 'Reply action unavailable or clipped.'
                    }
                }
                if ($buttons[0].Bounds.IntersectsWith($buttons[1].Bounds)) { throw 'Overlapping actions.' }
                if ([string]::IsNullOrEmpty($reply.AccessibleName)) { throw 'Missing reply label.' }
            } finally {
                $form.Dispose()
            }
        }
    }
}
Write-Output 'Context grouping, caret selection and 16 reply layout cases passed.'

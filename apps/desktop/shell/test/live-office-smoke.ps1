# Interactive Windows integration. Only uses new throwaway documents.
# Run with powershell.exe -NoProfile -File test/live-office-smoke.ps1
param([ValidateSet('word','excel','both')][string]$App = 'both')
$ErrorActionPreference = 'Stop'
$utf8 = [Text.UTF8Encoding]::new($false)
$scriptPath = (Resolve-Path (Join-Path $PSScriptRoot '..\live-office.ps1')).Path

function Assert-Result($condition, [string]$message) {
    if (-not $condition) { throw $message }
}

function Invoke-Bridge($body, [switch]$ExpectError) {
    # Do not attach if the user opened a second instance during the test.
    $running = @(Get-Process -Name $processName -ErrorAction SilentlyContinue)
    Assert-Result ($running.Count -eq 1 -and $running[0].Id -eq $ownedId) 'Unexpected Office process.'
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = Join-Path $PSHOME 'powershell.exe'
    $info.Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$scriptPath`""
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardInput = $true
    $info.RedirectStandardOutput = $true
    $info.StandardOutputEncoding = $utf8
    $child = [Diagnostics.Process]::Start($info)
    try {
        $bytes = $utf8.GetBytes((ConvertTo-Json -InputObject $body -Compress -Depth 5))
        $child.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
        $child.StandardInput.Close()
        $reading = $child.StandardOutput.ReadToEndAsync()
        if (-not $child.WaitForExit(15000)) { $child.Kill(); throw 'Timed out waiting for bridge' }
        $reply = ConvertFrom-Json -InputObject $reading.Result
        if ($ExpectError) {
            Assert-Result ($reply.ok -eq $false -and $reply.error) 'Expected safe refusal.'
        } else {
            Assert-Result ($reply.ok -eq $true) "Expected success: $($reply.error)"
            return $reply
        }
    } finally { $child.Dispose() }
}

function Test-WordSelection {
    $processName = 'WINWORD'
    Assert-Result (-not (Get-Process $processName -ErrorAction SilentlyContinue)) 'Close Word before running this test.'
    $word = New-Object -ComObject Word.Application
    $noSave = 0
    $doc = $null
    try {
        $ownedId = (Get-Process $processName).Id
        Assert-Result ($word.Documents.Count -eq 0 -and -not $word.Visible) 'Expected empty Word instance.'
        $word.AutomationSecurity = 3
        $doc = $word.Documents.Add()
        $word.WindowState = 2
        $word.Visible = $true
        $inspect = @{app='word'; action='inspect'}
        $before = Invoke-Bridge $inspect
        Assert-Result ($before.canWrite -and $before.text -ceq '') 'Expected empty Word cursor'
        $write = @{app='word'; action='apply'; token=$before.token; text="本周进展`n完成测试 ✅"}
        $after = Invoke-Bridge $write
        Assert-Result ($after.text -ceq $write.text -and -not $after.canWrite) 'Word readback mismatch'
        $content = $doc.Content.Text
        Assert-Result ($content -ceq "本周进展`r完成测试 ✅`r") 'Unexpected Word content'
        Invoke-Bridge $write -ExpectError
        $doc.Range(0, 4).Select()
        $selected = Invoke-Bridge $inspect
        Assert-Result (-not $selected.canWrite -and $selected.text -ceq '本周进展') 'Word selection not detected.'
        $write.token = $selected.token
        Invoke-Bridge $write -ExpectError
        $doc.Range(1, 1).Select()
        $write.token = (Invoke-Bridge $inspect).token
        $doc.Range(2, 2).Select()
        Invoke-Bridge $write -ExpectError
        Assert-Result ($doc.Content.Text -ceq $content) 'Refused operation changed the document.'
        $doc.TrackRevisions = $true
        Invoke-Bridge $inspect -ExpectError
        'Word smoke passed: insertion, Unicode, readback, selection, drift, revision protection.'
    } finally {
        if ($doc) { $doc.Close([ref]$noSave) }
        if ($word.Documents.Count -eq 0) { $word.Quit() }
    }
}

function Test-ExcelSelection {
    $processName = 'EXCEL'
    Assert-Result (-not (Get-Process $processName -ErrorAction SilentlyContinue)) 'Close Excel before running this test.'
    $excel = New-Object -ComObject Excel.Application
    $book = $null
    try {
        $ownedId = (Get-Process $processName).Id
        Assert-Result ($excel.Workbooks.Count -eq 0 -and -not $excel.Visible) 'Expected empty Excel instance.'
        $excel.AutomationSecurity = 3
        $book = $excel.Workbooks.Add()
        $sheet = $book.Worksheets.Item(1)
        $excel.WindowState = -4140
        $excel.Visible = $true
        $inspect = @{app='excel'; action='inspect'}
        $sheet.Range('B2:C3').Select()
        $before = Invoke-Bridge $inspect
        Assert-Result ($before.canWrite -and $before.rows.Count -eq 2) 'Expected empty Excel rectangle'
        $write = @{app='excel'; action='apply'; token=$before.token; rows=@(@('姓名','编号'),@('小林','001'))}
        $sheet.Range('C2:D3').Select()
        Invoke-Bridge $write -ExpectError
        $sheet.Range('B2:C3').Select()
        $copy = $write.Clone()
        $copy.rows = ,@('A','B')
        Invoke-Bridge $copy -ExpectError
        $copy.rows = @(@('A','B'),@('   =1+1',''))
        Invoke-Bridge $copy -ExpectError
        Assert-Result ($excel.WorksheetFunction.CountA($sheet.UsedRange) -eq 0) 'Refusal modified cells.'
        $after = Invoke-Bridge $write
        Assert-Result ($after.rows[1][1] -ceq '001' -and -not $after.canWrite) 'Excel readback mismatch'
        Assert-Result ($sheet.Range('B3').Value2 -ceq '小林' -and $sheet.Range('C3').Value2 -ceq '001') 'Unexpected Excel content.'
        $filled = Invoke-Bridge $inspect
        Assert-Result (-not $filled.canWrite -and $filled.rows[0][0] -ceq '姓名') 'Expected read-only preview.'
        $write.token = $filled.token
        Invoke-Bridge $write -ExpectError
        $sheet.Range('E4').Select()
        $write.token = (Invoke-Bridge $inspect).token
        $write.rows = ,@('0009')
        $single = Invoke-Bridge $write
        Assert-Result ($single.rows[0][0] -ceq '0009') 'Single-cell readback mismatch'
        $sheet.Range('F5').Formula = '=1+1'
        $sheet.Range('F5').Select()
        Invoke-Bridge $inspect -ExpectError
        $sheet.Range('G5:H5').Merge()
        $sheet.Range('G5').Select()
        Invoke-Bridge $inspect -ExpectError
        'Excel smoke passed: range identity, shape, text, formulas, merges, overwrite prevention and readback.'
    } finally {
        if ($book) { $book.Close($false) }
        if ($excel.Workbooks.Count -eq 0) { $excel.Quit() }
    }
}

if ($App -in @('word','both')) { Test-WordSelection }
if ($App -in @('excel','both')) { Test-ExcelSelection }

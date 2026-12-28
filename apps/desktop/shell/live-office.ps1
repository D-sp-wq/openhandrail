# Windows PowerShell 5.1. One UTF-8 JSON request over stdin, one result over stdout.
# Only attach to already-running, visible Office instances. Do not launch Office,
# activate windows, move selections, set application options, save or close files.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$utf8 = [Text.UTF8Encoding]::new($false, $true)
[Console]::OutputEncoding = $utf8
$script:failure = '无法连接 Office。请在本机打开 Word 或 Excel，退出编辑状态和对话框后重试。'
$script:dispatched = $false

function Stop-OfficeRequest([string]$message) {
    $script:failure = $message
    throw 'Request rejected'
}

function Assert-OfficeText($value, [int]$limit) {
    if ($value -isnot [string] -or $value.Length -gt $limit -or
        $value -match '[\x00-\x08\x0B\x0C\x0E-\x1F\x7F\u202A-\u202E\u2066-\u2069]') {
        Stop-OfficeRequest '文字过长或含有不支持的控制字符。'
    }
    # Reject unpaired surrogates before calling Office.
    [void]$utf8.GetByteCount($value)
}

function Get-OfficeFingerprint($state) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $bytes = $utf8.GetBytes((ConvertTo-Json -InputObject $state -Depth 6 -Compress))
        return [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant()
    } finally { $sha.Dispose() }
}

function Get-OfficeIdentity($office, $document, [string]$processName) {
    $window = $office.ActiveWindow
    if (-not $office.Visible -or -not $window.Visible -or -not $document -or
        $office.ProtectedViewWindows.Count -ne 0 -or $document.ReadOnly -ne $false -or
        $document.HasVBProject -ne $false) {
        Stop-OfficeRequest '仅支持可见、可编辑、无宏的普通文档。请退出受保护视图。'
    }
    Assert-OfficeText $document.Name 255
    $handle = [int]$window.Hwnd
    [uint32]$ownerId = 0
    [void][OfficeWindowOwner]::GetWindowThreadProcessId([IntPtr]$handle, [ref]$ownerId)
    $owner = Get-Process -Id $ownerId
    if (-not $handle -or $owner.ProcessName -ne $processName) {
        Stop-OfficeRequest '无法确认 Office 窗口身份。'
    }
    # The path is part of the local fingerprint only. Never include it in the preview.
    return @($owner.Id, $owner.StartTime.ToFileTimeUtc(), $handle, $document.FullName)
}

function Assert-OfficeApproval($request, $preview) {
    if ($request.token -cne $preview.token) {
        Stop-OfficeRequest '文档、内容或选区已变化，请重新读取并核对。'
    }
    if (-not $preview.canWrite) { Stop-OfficeRequest $preview.reason }
}

function Invoke-WordRequest($request) {
    $word = [Runtime.InteropServices.Marshal]::GetActiveObject('Word.Application')
    $document = $word.ActiveDocument
    $identity = Get-OfficeIdentity $word $document 'WINWORD'
    $selection = $word.Selection
    $range = $selection.Range.Duplicate
    $start = $range.Start
    $end = $range.End
    # wdMainTextStory, wdSelectionIP or wdSelectionNormal. See
    # https://learn.microsoft.com/en-us/office/vba/api/word.wdinformation
    if ($document.SaveFormat -notin @(12, 16, 24) -or $document.ProtectionType -ne -1 -or
        $document.TrackRevisions -or $document.Revisions.Count -or
        $document.Fields.Count -or $document.ContentControls.Count -or $document.InlineShapes.Count -or
        $document.Shapes.Count -or $document.MailMerge.State -ne 0 -or
        $selection.Type -notin @(1, 2) -or $range.StoryType -ne 1 -or
        $range.Tables.Count -or $range.Information(12) -or $range.Information(44) -or
        $range.Information(45) -or $range.Information(46) -or $range.Font.Hidden -ne 0) {
        Stop-OfficeRequest '请在普通 DOCX 正文内选择文字或放置光标。暂不支持修订、域、图形、表格选区和受保护文档。'
    }
    if ($end - $start -gt 12000) { Stop-OfficeRequest '请将选中文字缩减到 12000 字以内。' }
    $selected = [string]$range.Text
    Assert-OfficeText $selected 12000
    # Bind the insertion point to a small surrounding paragraph fragment and
    # document length. Only the actual selection is returned to the caller.
    $length = $document.Content.End
    $near = $document.Range([Math]::Max(0, $start - 64), [Math]::Min($length, $end + 64)).Text
    $token = Get-OfficeFingerprint @('word', $identity, $start, $end, $length, $near, $selected)
    $cursor = $start -eq $end -and $selection.Type -eq 1
    $location = if ($cursor) { "正文光标 $start" } else { "正文 $start–$end" }
    $result = @{
        ok = $true; token = $token; target = "$($document.Name) · $location"
        text = $selected.Replace("`r", "`n"); rows = @(); canWrite = $cursor
        reason = if ($cursor) { '' } else { '仅可读取选中文字。要插入正文，请先在 Word 单击放置光标并重新读取。' }
    }
    if ($request.action -ceq 'inspect') { return $result }
    Assert-OfficeApproval $request $result
    Assert-OfficeText $request.text 12000
    if ([string]::IsNullOrWhiteSpace($request.text)) { Stop-OfficeRequest '插入内容不能为空。' }
    $insert = $request.text.Replace("`r`n", "`r").Replace("`n", "`r")
    $current = $word.Selection
    if ($word.ActiveWindow.Hwnd -ne $identity[2] -or $word.ActiveDocument.FullName -cne $identity[3] -or
        $current.StoryType -ne 1 -or $current.Type -ne 1 -or $current.Start -ne $start -or
        $current.End -ne $start -or $document.Content.End -ne $length -or
        $range.Start -ne $start -or $range.End -ne $start) {
        Stop-OfficeRequest 'Word 光标已移动，请重新读取。'
    }
    # InsertAfter on the pinned, collapsed Range never replaces a selection.
    $script:dispatched = $true
    $range.InsertAfter($insert)
    if ($range.Start -ne $start -or [string]$range.Text -cne $insert -or
        $document.Content.End -ne $length + $insert.Length) { throw 'Readback failed' }
    $result.text = $insert.Replace("`r", "`n")
    $result.canWrite = $false
    $result.reason = '已插入并回读。再次操作前请重新读取。'
    return $result
}

function Read-ExcelCells($range, [int]$height, [int]$width) {
    $source = $range.Value2
    $empty = $true
    $total = 0
    $rows = @()
    for ($i = 1; $i -le $height; $i++) {
        $row = @()
        for ($j = 1; $j -le $width; $j++) {
            if ($height * $width -eq 1) { $value = $source } else { $value = $source[$i, $j] }
            if ($null -ne $value) { $empty = $false }
            $text = [string]$value
            Assert-OfficeText $text 2000
            $total += $text.Length
            if ($total -gt 32000) { Stop-OfficeRequest '所选表格超过 32000 字，请缩小范围。' }
            $row += $text
        }
        $rows += ,$row
    }
    return @{ rows = $rows; empty = $empty }
}

function New-ExcelValues($rows, [int]$height, [int]$width) {
    $shapeError = '请在 Excel 选择与待写入表格行列数完全相同的空白矩形。'
    if ($rows -isnot [array] -or $rows.Count -ne $height) { Stop-OfficeRequest $shapeError }
    $matrix = [object[,]]::new($height, $width)
    $total = 0
    for ($i = 0; $i -lt $height; $i++) {
        $row = $rows[$i]
        if ($row -isnot [array] -or $row.Count -ne $width) { Stop-OfficeRequest $shapeError }
        for ($j = 0; $j -lt $width; $j++) {
            $text = $row[$j]
            Assert-OfficeText $text 2000
            if ($text -match '^[\s\p{Cf}]*[=+@\-＝＋＠－]' -or $text.Contains("`r")) {
                Stop-OfficeRequest '仅允许静态文字。请移除公式、公式前缀或回车。'
            }
            if ($text.Length) {
                # Prefix every non-empty value as literal text. Keep the user's
                # number formats and preserve leading zeroes, dates and quotes.
                $matrix[$i, $j] = "'" + $text
                $total += $text.Length
            }
        }
    }
    if ($total -lt 1 -or $total -gt 32000) { Stop-OfficeRequest '表格需包含 1 到 32000 字。' }
    return ,$matrix
}

function Invoke-ExcelRequest($request) {
    $excel = [Runtime.InteropServices.Marshal]::GetActiveObject('Excel.Application')
    $book = $excel.ActiveWorkbook
    $identity = Get-OfficeIdentity $excel $book 'EXCEL'
    $sheet = $excel.ActiveSheet
    $range = $excel.Selection
    if (-not $excel.Ready -or -not $excel.Interactive -or $book.FileFormat -notin @(51, 61) -or
        $book.MultiUserEditing -or $book.ProtectStructure -or $book.Connections.Count -or
        $book.LinkSources(1) -or $book.LinkSources(2) -or $excel.ActiveWindow.SelectedSheets.Count -ne 1 -or
        $sheet.Type -ne -4167 -or $sheet.Visible -ne -1 -or $sheet.ProtectContents -or
        $sheet.ListObjects.Count -or $sheet.PivotTables().Count -or $sheet.OLEObjects().Count -or
        $sheet.QueryTables.Count -or $sheet.FilterMode -or $range.Areas.Count -ne 1) {
        Stop-OfficeRequest '请在普通 XLSX 工作表中选择一个矩形。暂不支持外部数据、筛选、智能表格、透视表或受保护区域。'
    }
    $height = $range.Rows.Count
    $width = $range.Columns.Count
    if ($height -lt 1 -or $height -gt 20 -or $width -lt 1 -or $width -gt 10) {
        Stop-OfficeRequest '请选择最多 20 行、10 列的矩形。'
    }
    # Mixed ranges return null rather than false. Reject unknown states too.
    if ($range.MergeCells -ne $false -or $range.HasFormula -ne $false -or
        $range.HasArray -ne $false -or $range.EntireColumn.Hidden -ne $false -or
        $range.EntireRow.Hidden -ne $false -or $range.Hyperlinks.Count -or
        ($range.PSObject.Properties['HasSpill'] -and $range.HasSpill -ne $false)) {
        Stop-OfficeRequest '请取消合并，避开隐藏、链接、公式和溢出单元格。'
    }
    Assert-OfficeText $sheet.Name 64
    $address = $range.Address()
    $cells = Read-ExcelCells $range $height $width
    $token = Get-OfficeFingerprint @('excel', $identity, $sheet.Index, $sheet.Name, $address, $cells.rows)
    $result = @{
        ok = $true; token = $token; target = "$($book.Name) · $($sheet.Name) · $address"
        text = ''; rows = $cells.rows; canWrite = $cells.empty
        reason = if ($cells.empty) { '' } else { '选区内已有内容，仅读取。要写入，请另选空白区域并重新读取。' }
    }
    if ($request.action -ceq 'inspect') { return $result }
    Assert-OfficeApproval $request $result
    $values = New-ExcelValues $request.rows $height $width
    # A mixed selection can have a null Validation.Type; check individual cells.
    foreach ($cell in $range.Cells) {
        if ($null -ne $cell.Validation.Type -or $cell.Comment) {
            Stop-OfficeRequest '请避开设置数据验证或带批注的单元格。'
        }
    }
    if ($excel.ActiveWindow.Hwnd -ne $identity[2] -or $excel.ActiveWorkbook.FullName -cne $identity[3] -or
        $excel.ActiveSheet.Name -cne $sheet.Name -or $excel.ActiveWindow.SelectedSheets.Count -ne 1 -or
        $excel.Selection.Address() -cne $address -or $range.Address() -cne $address -or
        $range.HasFormula -ne $false -or $excel.WorksheetFunction.CountA($range) -ne 0) {
        Stop-OfficeRequest 'Excel 选区或内容已变化，请重新读取。'
    }
    # One COM mutation to a pinned range. Do not retry or roll back an
    # ambiguous result; either action could overwrite a concurrent user edit.
    $script:dispatched = $true
    $range.Value2 = $values
    $after = Read-ExcelCells $range $height $width
    if ($range.HasFormula -ne $false -or
        (Get-OfficeFingerprint $after.rows) -cne (Get-OfficeFingerprint $request.rows)) {
        throw 'Readback failed'
    }
    $result.rows = $after.rows
    $result.canWrite = $false
    $result.reason = '已写入并回读。再次操作前请重新读取。'
    return $result
}

try {
    $reader = [IO.StreamReader]::new([Console]::OpenStandardInput(), $utf8, $false)
    $buffer = [char[]]::new(262145)
    $count = $reader.ReadBlock($buffer, 0, $buffer.Length)
    if ($count -ge $buffer.Length) { Stop-OfficeRequest '请求过长。' }
    $request = ConvertFrom-Json -InputObject ([string]::new($buffer, 0, $count))
    if ($request -isnot [pscustomobject] -or $request.app -isnot [string] -or
        $request.app -cnotin @('word', 'excel') -or $request.action -isnot [string] -or
        $request.action -cnotin @('inspect', 'apply') -or
        ($request.action -ceq 'apply' -and ($request.token -isnot [string] -or
         $request.token -cnotmatch '^[a-f0-9]{64}$'))) {
        Stop-OfficeRequest '请先选择应用并重新核对选区。'
    }
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class OfficeWindowOwner {
    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint processId);
}
'@
    $reply = if ($request.app -ceq 'word') { Invoke-WordRequest $request } else { Invoke-ExcelRequest $request }
} catch {
    if ($script:dispatched) { $script:failure = '可能已经写入。请先检查 Office 中的结果，勿直接重试。' }
    $reply = @{ ok = $false; error = $script:failure }
}
[Console]::WriteLine((ConvertTo-Json -InputObject $reply -Depth 6 -Compress))

param(
    [string]$AppDirectory = $PSScriptRoot,
    [string]$MediaDirectory = '',
    [switch]$ScanOnly,
    [switch]$ApplyUnique
)
$ErrorActionPreference = 'Stop'

function Get-ContentHash([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($algorithm.ComputeHash($stream))).Replace('-','') }
    finally { $stream.Dispose();$algorithm.Dispose() }
}

function Get-AppRoot([string]$Value) {
    $root = [IO.Path]::GetFullPath($Value.Trim().Trim('"'))
    if (-not (Test-Path -LiteralPath (Join-Path $root 'runtime\storage\files.json') -PathType Leaf)) {
        throw '未找到 runtime\storage\files.json，请将工具放到原测试版 EXE 所在文件夹。'
    }
    return $root.TrimEnd('\')
}

function Assert-Closed([string]$Root) {
    foreach ($process in @(Get-Process -Name 'ScriptToolbox-Test' -ErrorAction SilentlyContinue)) {
        if (-not $process.Path -or [IO.Path]::GetFullPath($process.Path) -eq (Join-Path $Root 'ScriptToolbox-Test.exe')) {
            throw '请先关闭本测试版窗口，等待任务结束，再扫描或修复；工具不会停止任何生成任务。'
        }
    }
}

function Find-Media([string]$Root, [string]$Folder) {
    Assert-Closed $Root
    $folderItem = Get-Item -LiteralPath $Folder
    if (-not $folderItem.PSIsContainer -or ($folderItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw '请选择实际的素材文件夹，不扫描快捷方式、符号链接或目录联接。'
    }
    $folderPath = $folderItem.FullName.TrimEnd('\')
    $indexPath = Join-Path $Root 'runtime\storage\files.json'
    $fingerprint = Get-ContentHash $indexPath
    $index = Get-Content -LiteralPath $indexPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($null -eq $index -or $index -is [Array]) { throw '素材索引格式错误，原文件未修改。' }
    $byName = @{}
    $byToken = @{}
    $queue = [Collections.Generic.Queue[string]]::new()
    $queue.Enqueue($folderPath)
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $fileCount = 0
    $directoryCount = 0
    while ($queue.Count) {
        if ($timer.Elapsed.TotalSeconds -gt 60 -or $fileCount -gt 200000 -or $directoryCount -gt 20000) {
            throw '扫描范围过大，请选择更具体的素材文件夹（通常为 runtime\output）。未修改索引。'
        }
        $directory = $queue.Dequeue()
        $directoryCount++
        foreach ($item in @(Get-ChildItem -LiteralPath $directory -Force)) {
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
            if ($item.PSIsContainer) { $queue.Enqueue($item.FullName); continue }
            $fileCount++
            if (-not $byName.ContainsKey($item.Name)) { $byName[$item.Name] = @() }
            $byName[$item.Name] += $item.FullName
            if ($item.Name -match '(?:^|_)([a-f0-9]{32}\.[a-z0-9]{1,8})$') {
                $token = $Matches[1]
                if (-not $byToken.ContainsKey($token)) { $byToken[$token] = @() }
                $byToken[$token] += $item.FullName
            }
        }
    }
    $rows = [Collections.Generic.List[object]]::new()
    foreach ($entry in $index.PSObject.Properties) {
        if ($entry.Name -notmatch '^[a-f0-9]{32}\.[a-z0-9]{1,8}$' -or -not $entry.Value.path -or -not $entry.Value.root) {
            throw '素材索引含无效登记，未修改任何文件。'
        }
        $old = [string]$entry.Value.path
        $name = [IO.Path]::GetFileName($old)
        $hits = @($byName[$name] | Where-Object { $_ })
        if ($hits.Count -eq 0) { $hits = @($byToken[$entry.Name] | Where-Object { $_ }) }
        $state = 'missing'
        $target = ''
        if ($hits.Count -gt 1) { $state = 'ambiguous' }
        elseif ($hits.Count -eq 1) {
            $target = [IO.Path]::GetFullPath($hits[0])
            if (-not $target.StartsWith($folderPath + '\', [StringComparison]::OrdinalIgnoreCase)) { throw '匹配文件超出所选素材目录。' }
            $state = 'matched'
            if ([IO.Path]::GetFullPath($old) -eq $target) { $state = 'unchanged' }
            elseif (Test-Path -LiteralPath $old -PathType Leaf) {
                if ((Get-ContentHash $old) -ne (Get-ContentHash $target)) {
                    $state = 'conflict'
                }
            }
        }
        $rows.Add([pscustomobject]@{Token=$entry.Name;Old=$old;Target=$target;State=$state})
    }
    return [pscustomobject]@{Root=$Root;Folder=$folderPath;IndexPath=$indexPath;Fingerprint=$fingerprint;Index=$index;
        Rows=$rows;ScannedFiles=$fileCount;Registered=$rows.Count;Matched=@($rows | Where-Object State -eq 'matched').Count;
        Unchanged=@($rows | Where-Object State -eq 'unchanged').Count;Missing=@($rows | Where-Object State -eq 'missing').Count;
        Ambiguous=@($rows | Where-Object State -eq 'ambiguous').Count;Conflict=@($rows | Where-Object State -eq 'conflict').Count}
}

function Repair-Media($Plan) {
    Assert-Closed $Plan.Root
    if ((Get-ContentHash $Plan.IndexPath) -ne $Plan.Fingerprint) {
        throw '预览后素材索引已变化，请重新扫描；没有覆盖新记录。'
    }
    if ($Plan.Matched -eq 0) { return '没有需要修改的唯一匹配，原登记保留。' }
    $prefix = $Plan.Folder + '\'
    foreach ($row in $Plan.Rows) {
        if ($row.State -ne 'matched') { continue }
        $item = Get-Item -LiteralPath $row.Target
        if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or -not $item.FullName.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)) {
            throw '预览后目标文件已变化，请重新扫描；未保存。'
        }
        # Check directory links again immediately before writing the index.
        $parent = $item.Directory
        while ($parent -and $parent.FullName.Length -ge $Plan.Folder.Length) {
            if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw '目标目录变成了联接，请重新扫描。' }
            $parent = $parent.Parent
        }
        $entry = $Plan.Index.PSObject.Properties[$row.Token].Value
        $entry.path = $item.FullName
        $entry.root = $item.DirectoryName
    }
    $backupDirectory = Join-Path (Join-Path $Plan.Root 'runtime\storage\.relink-backups') ((Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '-' + [Guid]::NewGuid().ToString('N'))
    [IO.Directory]::CreateDirectory($backupDirectory) | Out-Null
    $backup = Join-Path $backupDirectory 'files.json'
    $temp = $Plan.IndexPath + '.' + [Guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [IO.File]::WriteAllText($temp, ($Plan.Index | ConvertTo-Json -Depth 30), [Text.UTF8Encoding]::new($false))
        if ((Get-ContentHash $Plan.IndexPath) -ne $Plan.Fingerprint) { throw '素材索引已变化，请重新扫描。' }
        # Atomic replacement with an explicit backup, compatible with PowerShell 5.1.
        [IO.File]::Replace($temp, $Plan.IndexPath, $backup)
        $audit = @{changed=$Plan.Matched;unchanged=$Plan.Unchanged;missing=$Plan.Missing;ambiguous=$Plan.Ambiguous;
            conflict=$Plan.Conflict;media_root=$Plan.Folder;old_sha256=$Plan.Fingerprint;
            new_sha256=(Get-ContentHash $Plan.IndexPath);rows=$Plan.Rows.ToArray()}
        [IO.File]::WriteAllText((Join-Path $backupDirectory 'report.json'),($audit | ConvertTo-Json -Depth 10),[Text.UTF8Encoding]::new($false))
    } finally { if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp } }
    return "已重定位 $($Plan.Matched) 项；未找到、重名或冲突项保留原登记。备份：$backup"
}

try {
    $appRoot = Get-AppRoot $AppDirectory
    if (-not $MediaDirectory) { $MediaDirectory = Join-Path $appRoot 'runtime\output' }
    if ($ScanOnly -or $ApplyUnique) {
        $plan = Find-Media $appRoot $MediaDirectory
        $summary = @{registered=$plan.Registered;matched=$plan.Matched;unchanged=$plan.Unchanged;missing=$plan.Missing;ambiguous=$plan.Ambiguous;conflict=$plan.Conflict}
        if ($ApplyUnique) {
            if ($plan.Missing -or $plan.Ambiguous -or $plan.Conflict) { throw '自动修复要求全部可唯一定位；请使用界面预览并处理缺失或冲突。' }
            $summary.message = Repair-Media $plan
        }
        $summary | ConvertTo-Json -Compress
        exit 0
    }
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $form = New-Object Windows.Forms.Form
    $form.Text = 'Script Toolbox · 素材重定位'
    $form.Size = New-Object Drawing.Size(850,620)
    $form.StartPosition = 'CenterScreen'
    $form.MinimumSize = $form.Size
    $form.Font = New-Object Drawing.Font('Microsoft YaHei UI',10)
    $help = New-Object Windows.Forms.Label
    $help.SetBounds(18,15,795,74)
    $help.Text = "换电脑或换盘符后，在这里选择已拷贝的素材根目录。先扫描预览，再修复唯一匹配。`r`n只更新素材路径登记，不移动/删除文件，不改项目、API、工作流或提示词。`r`n请先关闭测试版；未找到的文件需先从原电脑拷贝。"
    $form.Controls.Add($help)
    $input = New-Object Windows.Forms.TextBox
    $input.SetBounds(18,100,645,28);$input.Text=$MediaDirectory
    $form.Controls.Add($input)
    $browse = New-Object Windows.Forms.Button
    $browse.SetBounds(675,98,135,32);$browse.Text='选择素材文件夹'
    $form.Controls.Add($browse)
    $scan = New-Object Windows.Forms.Button
    $scan.SetBounds(18,145,170,36);$scan.Text='1. 扫描并预览'
    $form.Controls.Add($scan)
    $apply = New-Object Windows.Forms.Button
    $apply.SetBounds(205,145,220,36);$apply.Text='2. 修复唯一匹配的素材';$apply.Enabled=$false
    $form.Controls.Add($apply)
    $output = New-Object Windows.Forms.TextBox
    $output.SetBounds(18,198,792,364);$output.Multiline=$true;$output.ReadOnly=$true;$output.ScrollBars='Both'
    $form.Controls.Add($output)
    $script:plan = $null
    $browse.Add_Click({$dialog=New-Object Windows.Forms.FolderBrowserDialog;$dialog.Description='选择已拷贝的素材根目录，通常为测试版 runtime\output';$dialog.SelectedPath=$input.Text;if($dialog.ShowDialog() -eq 'OK'){$input.Text=$dialog.SelectedPath};$dialog.Dispose()})
    $input.Add_TextChanged({$script:plan=$null;$apply.Enabled=$false})
    $scan.Add_Click({
        $scan.Enabled=$false;$browse.Enabled=$false;$apply.Enabled=$false;$input.Enabled=$false
        $output.Text='正在扫描，请稍候…';$output.Refresh()
        try {
            $script:plan=Find-Media $appRoot $input.Text
            $p=$script:plan
            $output.Text="共 $($p.Registered) 项登记；可修复 $($p.Matched)；已正确 $($p.Unchanged)；未找到 $($p.Missing)；重名 $($p.Ambiguous)；内容冲突 $($p.Conflict)。`r`n`r`n"
            foreach($row in $p.Rows){$output.AppendText("[$($row.State)] $($row.Old)`r`n  → $($row.Target)`r`n")}
            $apply.Enabled=$p.Matched -gt 0
        } catch {$script:plan=$null;$output.Text=$_.Exception.Message}
        finally {$scan.Enabled=$true;$browse.Enabled=$true;$input.Enabled=$true}
    })
    $apply.Add_Click({
        if(-not $script:plan){return}
        $apply.Enabled=$false;$scan.Enabled=$false;$browse.Enabled=$false;$input.Enabled=$false
        try {$output.Text=Repair-Media $script:plan;$script:plan=$null}
        catch {$output.Text=$_.Exception.Message}
        finally {$scan.Enabled=$true;$browse.Enabled=$true;$input.Enabled=$true}
    })
    [void]$form.ShowDialog();$form.Dispose()
} catch {
    if($ScanOnly -or $ApplyUnique){Write-Error $_.Exception.Message;exit 1}
    Add-Type -AssemblyName System.Windows.Forms
    [void][Windows.Forms.MessageBox]::Show($_.Exception.Message,'素材重定位未完成')
    exit 1
}

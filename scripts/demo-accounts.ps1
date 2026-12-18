param([switch]$Check)
$ErrorActionPreference = 'Stop'
$path = Join-Path (Split-Path $PSScriptRoot) '.local\demo-accounts.clixml'
if (!(Test-Path -LiteralPath $path)) {
    Write-Host '未找到本机测试账号清单。请在生成清单的原电脑上查看。'
    exit 1
}
try {
    $accounts = @(Import-Clixml -LiteralPath $path)
} catch {
    Write-Host '无法打开本机加密清单。请使用当初生成清单的 Windows 用户。'
    exit 1
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$form = [Windows.Forms.Form]::new()
$form.Text = '案轴 CaseAxis · 本机测试账号'
$form.StartPosition = 'CenterScreen'
$form.AutoSize = $true
$form.AutoSizeMode = 'GrowAndShrink'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.Font = [Drawing.Font]::new('Microsoft YaHei UI',10)
$form.BackColor = [Drawing.Color]::FromArgb(245,248,246)
$form.ForeColor = [Drawing.Color]::FromArgb(20,46,44)
$grid = [Windows.Forms.TableLayoutPanel]::new()
$grid.AutoSize = $true
$grid.Padding = [Windows.Forms.Padding]::new(20)
$grid.ColumnCount = 4
$form.Controls.Add($grid)

function Add-AccountLabel($value,$x,$y) {
    $label = [Windows.Forms.Label]::new()
    $label.Text = $value
    $label.Anchor = 'Left'
    $label.AutoSize = $true
    $label.Margin = [Windows.Forms.Padding]::new(7,10,18,10)
    $grid.Controls.Add($label,$x,$y)
}
Add-AccountLabel '身份' 0 0
Add-AccountLabel '姓名' 1 0
Add-AccountLabel '登录账号' 2 0
Add-AccountLabel '密码' 3 0
$row = 0
foreach ($item in $accounts) {
    $row++
    Add-AccountLabel $item.Role 0 $row
    Add-AccountLabel $item.Name 1 $row
    Add-AccountLabel $item.Login 2 $row
    if ($item.Login -eq 'lead') {
        Add-AccountLabel '沿用你原来的密码' 3 $row
        continue
    }
    if ($item.Password -isnot [Security.SecureString] -or $item.Password.Length -lt 12) {
        throw '本机账号清单不完整。'
    }
    $cell = [Windows.Forms.FlowLayoutPanel]::new()
    $cell.AutoSize = $true
    $box = [Windows.Forms.TextBox]::new()
    $box.ReadOnly = $true
    $box.Width = 224
    $box.Font = [Drawing.Font]::new('Consolas',11)
    $box.Text = '••••••••••••'
    $cell.Controls.Add($box)
    $button = [Windows.Forms.Button]::new()
    $button.AutoSize = $true
    $button.Text = '显示'
    $button.Tag = $item
    $button.Add_Click({
        $field = $this.Parent.Controls[0]
        if ($this.Text -eq '显示') {
            $field.Text = [Net.NetworkCredential]::new('', $this.Tag.Password).Password
            $this.Text = '隐藏'
            $field.Focus() | Out-Null
            $field.SelectAll()
        } else {
            $field.Text = '••••••••••••'
            $this.Text = '显示'
        }
    })
    $cell.Controls.Add($button)
    $grid.Controls.Add($cell,3,$row)
}
Add-AccountLabel '点击显示后可按 Ctrl+C 复制。请勿截图或分享密码。只有主办账号预置了案件。' 0 ($row+1)
$grid.SetColumnSpan($grid.GetControlFromPosition(0,($row+1)),4)
try {
    if ($Check) {
        if ($row -ne 7) {throw '测试账号数量不符。'}
        Write-Host "账号清单检查通过，共 $row 个身份。"
    } else {
        [void]$form.ShowDialog()
    }
} finally {
    $form.Dispose()
}

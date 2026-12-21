$ErrorActionPreference = "Stop"
$source = Join-Path $PSScriptRoot "..\..\.local\media-tools"
$voice = New-Object -ComObject SAPI.SpVoice
$items = @(
    @('Huihui', '你欠我的二十万元什么时候可以还给我'),
    @('David', 'I can return the money on Monday next week.'),
    @('Huihui', '请把银行卡的转账记录发给我'),
    @('David', 'Of course I will send the transfer receipt to you.')
)
for ($i=0; $i -lt $items.Count; $i++) {
    $speaker = $items[$i][0]
    $matched = $voice.GetVoices() | Where-Object { $_.GetDescription().Contains($speaker) }
    if (-not $matched) { throw "Missing installed SAPI voice $speaker" }
    $voice.Voice = $matched
    $stream = New-Object -ComObject SAPI.SpFileStream
    $stream.Format.Type = 18
    $stream.Open([IO.Path]::GetFullPath((Join-Path $source "speaker-$i.wav")), 3, $false)
    try {
        $voice.AudioOutputStream = $stream
        [void]$voice.Speak($items[$i][1])
    } finally { $stream.Close() }
}

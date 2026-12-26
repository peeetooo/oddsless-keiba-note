# setup_oikiri_task.ps1 - keiba-yoso を「未取得なら取る」方式に変える(元の設定は keiba-yoso_backup.xml に保存)
# 金18:00から24時間、30分おき + スリープ復帰の2分後。取得済みなら oikiri_auto.py がすぐ終わる。
$ErrorActionPreference = "Stop"
$dir = "$env:USERPROFILE\Downloads\keiba-app"
$bak = "$dir\keiba-yoso_backup.xml"
if (-not (Test-Path $bak)) { Export-ScheduledTask -TaskName "keiba-yoso" | Out-File $bak -Encoding unicode }
$pyw = Join-Path (Split-Path (python -c "import sys;print(sys.executable)")) "pythonw.exe"
if (-not (Test-Path $pyw)) { throw "pythonw.exe not found: $pyw" }
$a = New-ScheduledTaskAction -Execute $pyw -Argument "-X utf8 oikiri_auto.py" -WorkingDirectory $dir
$t1 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Friday -At 18:00
$t1.Repetition = (New-ScheduledTaskTrigger -Once -At 18:00 -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Days 1)).Repetition
$c = Get-CimClass -ClassName MSFT_TaskEventTrigger -Namespace Root/Microsoft/Windows/TaskScheduler
$t2 = New-CimInstance -CimClass $c -ClientOnly
$t2.Enabled = $true
$t2.Delay = "PT2M"
$t2.Subscription = "<QueryList><Query Id='0' Path='System'><Select Path='System'>*[System[Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and EventID=1]]</Select></Query></QueryList>"
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -ExecutionTimeLimit (New-TimeSpan -Hours 3) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
Set-ScheduledTask -TaskName "keiba-yoso" -Action $a -Trigger @($t1, $t2) -Settings $s | Out-Null
Get-ScheduledTask -TaskName "keiba-yoso" | Select-Object TaskName, State

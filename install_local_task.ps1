param(
    [Parameter(Mandatory=$true)][string]$PythonPath,
    [string]$EntryPoint = (Join-Path $PSScriptRoot 'telegram_local.py'),
    [string]$PrivateDirectory = (Join-Path $PSScriptRoot 'runtime')
)
$ErrorActionPreference = 'Stop'
$taskPython = (Resolve-Path -LiteralPath $PythonPath).Path
$taskEntry = (Resolve-Path -LiteralPath $EntryPoint).Path
$taskPrivate = (Resolve-Path -LiteralPath $PrivateDirectory).Path
if (-not (Test-Path -LiteralPath (Join-Path $taskPrivate 'credentials.dpapi'))) {
    throw 'Autorize o leitor por QR code antes de agendar.'
}
$taskArguments = '"' + $taskEntry + '" --sync-config --private-dir "' + $taskPrivate + '"'
$taskAction = New-ScheduledTaskAction -Execute $taskPython -Argument $taskArguments -WorkingDirectory (Split-Path $taskEntry)
$taskTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 15)
$taskSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 13) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$taskUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskPrincipal = New-ScheduledTaskPrincipal -UserId $taskUser -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'PrecoMonitorTelegram' -Action $taskAction -Trigger $taskTrigger -Settings $taskSettings -Principal $taskPrincipal -Description 'Pesquisa os produtos ativos nos grupos e canais autorizados; mantém a sessão cifrada neste Windows.' -Force | Select-Object TaskName,State

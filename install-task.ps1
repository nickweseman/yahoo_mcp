#Requires -Version 5.1
<#
.SYNOPSIS
    Registers the YahooMailMCP Windows Task Scheduler logon task with Author = _Nick.

.DESCRIPTION
    Creates or updates a per-user AtLogOn scheduled task that launches start-yahoo-mcp.ps1
    hidden in the user's interactive desktop session (required for Classic Outlook COM),
    configures restart-on-failure, ignores duplicate launches, and sets
    <RegistrationInfo><Author>_Nick</Author> in valid XSD order.
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'YahooMailMCP'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$PythonWExe = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $PythonWExe)) {
    Write-Error "pythonw.exe not found at $PythonWExe. Create .venv and install requirements.txt first."
    exit 1
}

$CurrentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

# Use pythonw.exe (GUI subsystem) so Windows 11 Terminal never opens a console window.
$action = New-ScheduledTaskAction `
    -Execute $PythonWExe `
    -Argument '-m outlook_mcp.server' `
    -WorkingDirectory $PSScriptRoot

$trigger = New-ScheduledTaskTrigger -AtLogOn -User $CurrentUser

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -StartWhenAvailable

$principal = New-ScheduledTaskPrincipal -UserId $CurrentUser -LogonType Interactive -RunLevel Limited

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description 'Starts the local read + draft-only Yahoo Mail Classic Outlook COM MCP server on 127.0.0.1:8891.' `
    -Force | Out-Null

# Set <RegistrationInfo><Author>_Nick</Author> in valid XSD order (after <Date>, before <Description>)
$xmlText = Export-ScheduledTask -TaskName $TaskName
[xml]$xml = $xmlText
$nsMgr = New-Object System.Xml.XmlNamespaceManager($xml.NameTable)
$nsUri = $xml.DocumentElement.NamespaceURI
$nsMgr.AddNamespace('t', $nsUri)

$regInfo = $xml.SelectSingleNode('/t:Task/t:RegistrationInfo', $nsMgr)
$authorNode = $regInfo.SelectSingleNode('t:Author', $nsMgr)
if ($null -eq $authorNode) {
    $authorNode = $xml.CreateElement('Author', $nsUri)
    $descNode = $regInfo.SelectSingleNode('t:Description', $nsMgr)
    if ($null -ne $descNode) {
        [void]$regInfo.InsertBefore($authorNode, $descNode)
    } else {
        [void]$regInfo.AppendChild($authorNode)
    }
}
$authorNode.InnerText = '_Nick'

Register-ScheduledTask -TaskName $TaskName -Xml $xml.OuterXml -Force | Out-Null

$verified = Get-ScheduledTask -TaskName $TaskName
Write-Output "Registered Task '$($verified.TaskName)' | Author: $($verified.Author) | State: $($verified.State)"

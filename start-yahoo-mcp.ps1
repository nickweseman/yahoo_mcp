#Requires -Version 5.1
<#
.SYNOPSIS
    Starts the local Python Classic Outlook COM MCP server on loopback (read + draft-only).

.DESCRIPTION
    Reads `yahoo-mcp:token-hash` from Windows Credential Manager (Generic Credentials),
    verifies the git-ignored mailbox allowlist (`data/allowed_accounts.txt`) exists,
    prevents double-bind via a named mutex + port check, and launches
    `.venv\Scripts\python.exe -m outlook_mcp.server` bound to 127.0.0.1:8891.

    Fails closed if the token hash or allowlist is missing/malformed.
    Never prompts for, prints, or persists secrets.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$BindHost = '127.0.0.1'
$BindPort = 8891
$MutexName = "Local\yahoo-mcp-server-$BindPort"
$TokenHashTarget = 'yahoo-mcp:token-hash'
$AllowlistPath = Join-Path $PSScriptRoot 'data\allowed_accounts.txt'
$PythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

# P/Invoke wrapper for Windows Credential Manager (CredReadW / CredFree)
if (-not ('YahooMcp.CredManager' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;

namespace YahooMcp {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    internal struct CREDENTIAL {
        public uint Flags;
        public uint Type;
        public string TargetName;
        public string Comment;
        public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
        public uint CredentialBlobSize;
        public IntPtr CredentialBlob;
        public uint Persist;
        public uint AttributeCount;
        public IntPtr Attributes;
        public string TargetAlias;
        public string UserName;
    }

    public sealed class GenericCredential {
        public string TargetName { get; set; }
        public string UserName { get; set; }
        public string Secret { get; set; }
    }

    public static class CredManager {
        private const uint CRED_TYPE_GENERIC = 1;

        [DllImport("advapi32.dll", EntryPoint = "CredReadW", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool CredRead(string target, uint type, uint flags, out IntPtr credentialPtr);

        [DllImport("advapi32.dll", SetLastError = true)]
        private static extern void CredFree(IntPtr buffer);

        public static GenericCredential ReadGeneric(string targetName) {
            IntPtr credPtr;
            if (!CredRead(targetName, CRED_TYPE_GENERIC, 0, out credPtr)) {
                return null;
            }
            try {
                CREDENTIAL cred = (CREDENTIAL)Marshal.PtrToStructure(credPtr, typeof(CREDENTIAL));
                string secret = string.Empty;
                if (cred.CredentialBlob != IntPtr.Zero && cred.CredentialBlobSize > 0) {
                    byte[] bytes = new byte[cred.CredentialBlobSize];
                    Marshal.Copy(cred.CredentialBlob, bytes, 0, (int)cred.CredentialBlobSize);
                    secret = Encoding.Unicode.GetString(bytes);
                }
                return new GenericCredential {
                    TargetName = cred.TargetName,
                    UserName = cred.UserName ?? string.Empty,
                    Secret = secret
                };
            } finally {
                CredFree(credPtr);
            }
        }
    }
}
'@
}

function Write-Log {
    param([string]$Message)
    $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    Write-Output "[$ts] [yahoo-mcp] $Message"
}

# 1. Verify local Python venv is installed
if (-not (Test-Path -LiteralPath $PythonExe)) {
    Write-Error "Python venv not found at $PythonExe. Create .venv and install requirements.txt first."
    exit 1
}

# 2. Prevent double-bind via named mutex + active listener check
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($false, $MutexName, [ref]$createdNew)
$hasMutex = $false
try {
    try {
        $hasMutex = $mutex.WaitOne(0, $false)
    } catch [System.Threading.AbandonedMutexException] {
        $hasMutex = $true
    }

    if (-not $hasMutex) {
        $listener = Get-NetTCPConnection -LocalAddress $BindHost -LocalPort $BindPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($listener) {
            Write-Log "Already running on ${BindHost}:${BindPort} (PID $($listener.OwningProcess)); exiting without double-bind."
        } else {
            Write-Log "Launcher mutex '$MutexName' is already held by another instance; exiting without double-bind."
        }
        exit 0
    }

    $existingListener = Get-NetTCPConnection -LocalAddress $BindHost -LocalPort $BindPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($existingListener) {
        Write-Error "Port ${BindHost}:${BindPort} is already in use by PID $($existingListener.OwningProcess). Refusing to start."
        exit 1
    }

    # 3. Validate token hash + allowlist (fail closed)
    $errors = New-Object System.Collections.Generic.List[string]

    $tokenCred = [YahooMcp.CredManager]::ReadGeneric($TokenHashTarget)
    $tokenHash = $null
    if ($null -eq $tokenCred -or [string]::IsNullOrWhiteSpace($tokenCred.Secret)) {
        $errors.Add("Missing or empty Generic Credential: '$TokenHashTarget' (Password must contain the scrypt`$... hash).")
    } else {
        $tokenHash = $tokenCred.Secret.Trim()
        if (-not $tokenHash.StartsWith('scrypt$')) {
            $errors.Add("Invalid format in Generic Credential '$TokenHashTarget' (expected 'scrypt`$...' hash).")
        }
    }

    if (-not (Test-Path -LiteralPath $AllowlistPath)) {
        $errors.Add("Missing mailbox allowlist file: '$AllowlistPath' (one Yahoo email address per line; git-ignored).")
    }

    if ($errors.Count -gt 0) {
        Write-Error ("Fail-closed: cannot start yahoo-mcp:`n - " + ($errors -join "`n - "))
        exit 1
    }

    # 4. Warn if Classic Outlook is not currently running (COM requires Outlook in desktop session)
    if (-not (Get-Process -Name 'OUTLOOK' -ErrorAction SilentlyContinue)) {
        Write-Log "Note: Classic Outlook (OUTLOOK.exe) is not currently running; COM calls require Outlook open in this desktop session."
    }

    # 5. Configure process environment in memory only
    $env:HOST = $BindHost
    $env:PORT = "$BindPort"
    $env:MCP_AUTH_TOKEN_HASH = $tokenHash
    $env:YAHOO_MCP_ALLOWLIST_FILE = $AllowlistPath
    $env:YAHOO_MCP_MUTEX_HELD = '1'

    Write-Log "Starting Python Classic Outlook COM MCP server on ${BindHost}:${BindPort} (draft-only, scrypt-bearer)."
    Push-Location $PSScriptRoot
    try {
        & $PythonExe -m outlook_mcp.server
        $exitCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    Write-Log "Server process exited with code $exitCode."
    exit $exitCode
} finally {
    Remove-Item -Path 'Env:MCP_AUTH_TOKEN_HASH' -ErrorAction SilentlyContinue
    if ($hasMutex) {
        $mutex.ReleaseMutex()
    }
    $mutex.Dispose()
}

#Requires -Version 5.1
<#
.SYNOPSIS
    Starts the pinned @n24q02m/email MCP server in draft-only HTTP mode on loopback.

.DESCRIPTION
    Reads the bearer token hash and seven Yahoo Mail credentials from Windows Credential
    Manager (Generic Credentials), builds EMAIL_CREDENTIALS in memory, enforces
    loopback-only binding and draft-only mode, prevents double-bind, and launches
    node ./node_modules/@n24q02m/email/bin/cli.mjs --http.

    Fails closed if any required Credential Manager entry is missing or empty.
    Never prompts for, prints, or persists secrets.

.PARAMETER GateTest
    Pre-credential gate verification mode. Still requires yahoo-mcp:token-hash from
    Windows Credential Manager and enforces all security env vars, but substitutes seven
    synthetic placeholder accounts instead of reading yahoo-mcp:account-1..7.
#>
[CmdletBinding()]
param(
    [switch]$GateTest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$BindHost = '127.0.0.1'
$BindPort = 8891
$MutexName = "Local\yahoo-mcp-server-$BindPort"

$AccountCount = 7
$TokenHashTarget = 'yahoo-mcp:token-hash'
$AccountTargets = 1..$AccountCount | ForEach-Object { "yahoo-mcp:account-$_" }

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

function Resolve-NodeExe {
    $cmd = Get-Command node -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) {
        return $cmd.Source
    }
    $fallback = Join-Path $env:ProgramFiles 'nodejs\node.exe'
    if (Test-Path -LiteralPath $fallback) {
        return $fallback
    }
    throw 'node.exe not found on PATH or in Program Files\nodejs.'
}

# 1. Verify pinned package is installed
$CliPath = Join-Path $PSScriptRoot 'node_modules\@n24q02m\email\bin\cli.mjs'
if (-not (Test-Path -LiteralPath $CliPath)) {
    Write-Error "Pinned server binary not found at $CliPath. Run 'npm ci' first."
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

    # 3. Read required credentials from Windows Credential Manager (fail closed)
    $errors = New-Object System.Collections.Generic.List[string]

    $tokenCred = [YahooMcp.CredManager]::ReadGeneric($TokenHashTarget)
    $tokenHash = $null
    if ($null -eq $tokenCred -or [string]::IsNullOrWhiteSpace($tokenCred.Secret)) {
        $errors.Add("Missing or empty Generic Credential: '$TokenHashTarget' (Password must contain the scrypt`$... hash).")
    } else {
        $tokenHash = $tokenCred.Secret.Trim()
        if (-not $tokenHash.StartsWith('scrypt$')) {
            $errors.Add("Invalid format in Generic Credential '$TokenHashTarget' (expected 'scrypt`$...' hash from 'token hash').")
        }
    }

    $credentialEntries = New-Object System.Collections.Generic.List[string]
    if ($GateTest) {
        1..$AccountCount | ForEach-Object {
            $credentialEntries.Add("gate-test-$_@yahoo.com:placeholder-not-real")
        }
    } else {
        foreach ($target in $AccountTargets) {
            $cred = [YahooMcp.CredManager]::ReadGeneric($target)
            if ($null -eq $cred) {
                $errors.Add("Missing Generic Credential: '$target' (User name = Yahoo email, Password = Yahoo App Password).")
                continue
            }
            $email = $cred.UserName.Trim()
            $appPass = $cred.Secret.Trim()
            if ([string]::IsNullOrWhiteSpace($email) -or -not $email.Contains('@')) {
                $errors.Add("Generic Credential '$target' is missing a valid email address in User name.")
                continue
            }
            if ([string]::IsNullOrWhiteSpace($appPass)) {
                $errors.Add("Generic Credential '$target' has an empty Password.")
                continue
            }
            $domain = $email.Split('@')[1].ToLowerInvariant()
            if ($domain -eq 'yahoo.com' -or $domain.EndsWith('.yahoo.com')) {
                $credentialEntries.Add("${email}:${appPass}")
            } else {
                # Non-yahoo.com Yahoo-hosted domains (e.g. ymail.com, rocketmail.com, att.net)
                $credentialEntries.Add("${email}:${appPass}:imap.mail.yahoo.com:993:smtp.mail.yahoo.com:465:tls")
            }
        }
    }

    if ($errors.Count -gt 0) {
        Write-Error ("Fail-closed: cannot start yahoo-mcp due to missing or invalid Windows Credential Manager entries:`n - " + ($errors -join "`n - "))
        exit 1
    }

    # 4. Configure child process environment in memory only
    $env:HOST = $BindHost
    $env:PORT = "$BindPort"
    $env:MCP_AUTH_MODE = 'token'
    $env:MCP_AUTH_TOKEN_HASH = $tokenHash
    $env:EMAIL_MCP_DRAFT_ONLY = '1'
    $env:EMAIL_ACCOUNTS_FILE = 'off'
    $env:EMAIL_CREDENTIALS = ($credentialEntries -join ',')

    # Explicitly clear dangerous or conflicting env vars
    foreach ($varName in @(
        'EMAIL_SKIP_CONFIRMATION',
        'EMAIL_CONFIRMATION_ALLOWLIST',
        'EMAIL_USER',
        'EMAIL_APP_PASSWORD',
        'EMAIL_MCP_TOKEN_HASH'
    )) {
        Remove-Item -Path "Env:$varName" -ErrorAction SilentlyContinue
    }

    $nodeExe = Resolve-NodeExe
    if ($GateTest) {
        Write-Log "GATE-TEST MODE: starting on ${BindHost}:${BindPort} with $($credentialEntries.Count) synthetic placeholder credentials (no real Yahoo accounts), EMAIL_MCP_DRAFT_ONLY=1, MCP_AUTH_MODE=token."
    } else {
        Write-Log "Starting on ${BindHost}:${BindPort} with $($credentialEntries.Count) accounts loaded from Credential Manager, EMAIL_MCP_DRAFT_ONLY=1, MCP_AUTH_MODE=token."
    }

    & $nodeExe $CliPath --http
    $exitCode = $LASTEXITCODE
    Write-Log "Server process exited with code $exitCode."
    exit $exitCode
} finally {
    foreach ($secretVar in @('EMAIL_CREDENTIALS', 'MCP_AUTH_TOKEN_HASH')) {
        Remove-Item -Path "Env:$secretVar" -ErrorAction SilentlyContinue
    }
    if ($hasMutex) {
        $mutex.ReleaseMutex()
    }
    $mutex.Dispose()
}

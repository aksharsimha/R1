# Copy TOM's memory from the server back to this laptop, to read it or keep a backup.
# It goes into tom_data_server\<date>, never over the laptop's own tom_data.
#
#   .\deploy\server\pull_data.ps1 -Server 203.0.113.5 -User ubuntu
#   Add -Key C:\Users\you\.ssh\tom.key if your server uses a key instead of a password.
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [string]$Key = "",
    [string]$User = "ubuntu",
    [string]$RemoteDir = "tom"
)
$ErrorActionPreference = "Stop"
$repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$dest = Join-Path $repo ("tom_data_server\" + (Get-Date -Format "yyyy-MM-dd_HHmm"))
New-Item -ItemType Directory -Force $dest | Out-Null
$options = @("-r")
if ($Key) { $options += @("-i", $Key) }
scp @options "${User}@${Server}:${RemoteDir}/tom_data" $dest
if ($LASTEXITCODE -ne 0) { throw "copy failed" }
Write-Output "Copied to $dest"

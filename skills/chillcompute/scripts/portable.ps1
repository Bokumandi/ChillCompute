param([string]$Folder=$env:HWI_HOME, [switch]$Launch,
      [string]$LogPath, [ValidateRange(1,900)][int]$WaitSeconds=120)
$ErrorActionPreference='Stop'
if (!$Folder) { $Folder='C:\Exe-dll-tools\HWI' }
$exe=(Get-Item -LiteralPath (Join-Path $Folder HWiNFO64.exe)).FullName
$hash=(Get-FileHash -LiteralPath $exe).Hash
$version=(Get-Item -LiteralPath $exe).VersionInfo.FileVersion
[pscustomobject]@{Path=$exe;Version=$version;SHA256=$hash}
if ($version -ne '8.61-6145' -or $hash -ne '84A038C23426C9D2BA4AC7E16044C0E4EB6698AC1C5E09CD6C5D39610B4A0D88') { throw 'Unexpected portable build' }
if ($LogPath) {
    $LogPath=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($LogPath)
    if ([IO.Path]::GetExtension($LogPath) -ne '.csv' -or
        !(Test-Path -LiteralPath (Split-Path $LogPath) -PathType Container)) {throw 'Choose a CSV in an existing folder'}
    Write-Host "HOLD | Sensors-only > Start Logging | 2000 ms | $LogPath"
    if (Test-Path -LiteralPath $LogPath) {Write-Host 'Existing log. Do not overwrite. Verify the active session.'}
}
if ($Launch -and (Get-Process HWiNFO64 -ErrorAction SilentlyContinue)) {
    Write-Host 'Existing session preserved. Check its executable, version and sensor settings.'
} elseif ($Launch) {
    if ((Get-AuthenticodeSignature -LiteralPath $exe).Status -ne 'Valid') {throw 'Signature not verified'}
    Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe) -WindowStyle Normal
}
if ($LogPath) {
    $timer=[Diagnostics.Stopwatch]::StartNew()
    while (!(Test-Path -LiteralPath $LogPath -PathType Leaf) -or
           (Get-Item -LiteralPath $LogPath).Length -eq 0) {
        if ($timer.Elapsed.TotalSeconds -ge $WaitSeconds) {throw 'HOLD | No log. Check Sensors and Start Logging.'}
        Start-Sleep -Milliseconds 500
    }
    & python -B -u (Join-Path $PSScriptRoot 'watch.py') $LogPath --live
    if ($LASTEXITCODE -ne 0) {throw 'HOLD | Reader stopped. Review diagnostics before restarting.'}
}

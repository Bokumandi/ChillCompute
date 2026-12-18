param([string]$Folder=$env:HWI_HOME, [switch]$Launch)
$ErrorActionPreference='Stop'
if (!$Folder) { $Folder='C:\Exe-dll-tools\HWI' }
$exe=(Get-Item -LiteralPath (Join-Path $Folder HWiNFO64.exe)).FullName
$hash=(Get-FileHash -LiteralPath $exe).Hash
$version=(Get-Item -LiteralPath $exe).VersionInfo.FileVersion
[pscustomobject]@{Path=$exe;Version=$version;SHA256=$hash}
if ($version -ne '8.61-6145' -or $hash -ne '84A038C23426C9D2BA4AC7E16044C0E4EB6698AC1C5E09CD6C5D39610B4A0D88') { throw 'Unexpected portable build' }
if ($Launch) {
    if (Get-Process HWiNFO64 -ErrorAction SilentlyContinue) { throw 'Check existing HWiNFO session' }
    if ((Get-AuthenticodeSignature -LiteralPath $exe).Status -ne 'Valid') {throw 'Signature not verified'}
    Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe) -WindowStyle Normal
}

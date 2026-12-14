param([Parameter(Mandatory)][string]$OutputDirectory)
$ErrorActionPreference='Stop'
$OutputDirectory=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
$null=[IO.Directory]::CreateDirectory($OutputDirectory)
$brand=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../../release/SCIAutoTray.ico')).Path
$ico=Join-Path $OutputDirectory 'SCIAutoTray.ico'
if(-not [IO.File]::Exists($ico)){
    [IO.File]::Copy($brand,$ico,$false)
}elseif((Get-FileHash -LiteralPath $brand).Hash -ne (Get-FileHash -LiteralPath $ico).Hash){
    throw 'Output directory contains a different SCIAutoTray.ico'
}
$iconArg="/win32icon:$ico"
$csc=Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$output=Join-Path (Resolve-Path -LiteralPath $OutputDirectory) 'SCIAutoTray.exe'
$source=Join-Path $PSScriptRoot 'SCIAutoTray.cs'
& $csc /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 $iconArg /reference:System.Windows.Forms.dll /reference:System.Drawing.dll "/out:$output" $source
exit $LASTEXITCODE

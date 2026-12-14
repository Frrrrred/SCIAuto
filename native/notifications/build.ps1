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
$framework=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$meta=Join-Path $env:WINDIR 'System32\WinMetadata'
$csc=Join-Path $framework 'csc.exe'
$refs=@('Windows.Foundation','Windows.Data','Windows.UI') | ForEach-Object {"/reference:$meta\$_.winmd"}
$refs+="/reference:$framework\System.Runtime.WindowsRuntime.dll"
$refs+="/reference:$framework\System.Runtime.dll"
& $csc /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 $iconArg "/out:$OutputDirectory\SCIAutoNotify.exe" @refs "$PSScriptRoot\SCIAutoNotify.cs" "$PSScriptRoot\Shortcut.cs"
exit $LASTEXITCODE


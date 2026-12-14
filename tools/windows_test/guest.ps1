param([Parameter(Mandatory)][string]$GuestRoot,[Parameter(Mandatory)][string]$OutFolder)
$ErrorActionPreference='Stop'
if ($env:USERNAME -ne 'WDAGUtilityAccount' -or $GuestRoot -ne 'C:\SCIAutoTest' -or $OutFolder -ne 'C:\SCIAutoResults') {
    throw 'Guest account or dedicated paths differ.'
}
if (!(New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Guest provisioning needs the default Sandbox administrator token.'
}
$tree=Join-Path $GuestRoot 'input'
$py=Join-Path $tree 'runtime\python.exe'
$edition=Join-Path $GuestRoot 'edition'
$build=& $py -I -B (Join-Path $tree 'test\check_build.py') $tree $edition
if ($LASTEXITCODE -ne 0) { throw 'Clean build or manifest verification failed.' }
$build | Set-Content (Join-Path $OutFolder 'build.json') -Encoding UTF8
$revision=($build | ConvertFrom-Json).edition
if ($revision -notmatch '^[0-9a-f]{64}$') {throw 'Edition digest missing.'}
$product=Join-Path $edition "versions\$revision\product"
$smoke=& $py -I -B (Join-Path $tree 'test\http_smoke.py') $product (Join-Path $GuestRoot 'http-projects')
if ($LASTEXITCODE -ne 0) { throw 'New project or conversation check failed.' }
$smoke | Set-Content (Join-Path $OutFolder 'http.json') -Encoding UTF8
$view=& $py -I -B (Join-Path $tree 'test\ego_visit.py') $tree $edition (Join-Path $GuestRoot 'http-projects') $OutFolder
if ($LASTEXITCODE -ne 0) {throw 'Guest ego screen check failed. Earlier receipts are retained.'}
$view | Set-Content -LiteralPath (Join-Path $OutFolder 'guest-ego.json') -Encoding UTF8

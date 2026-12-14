param([Parameter(Mandatory)][string]$Config)
$ErrorActionPreference='Stop'
$xml=[xml](Get-Content -LiteralPath $Config -Raw)
$r=(Get-Item -LiteralPath $Config).Directory.FullName
$archive=Join-Path $r 'inputs\candidate.zip'
$hash=(Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
$maps=$xml.Configuration.MappedFolders.MappedFolder
if ($xml.Configuration.Networking -ne 'Disable' -or $xml.Configuration.ClipboardRedirection -ne 'Disable' -or
    $maps.Count -ne 2 -or $maps[0].ReadOnly -ne 'true' -or $maps[1].ReadOnly -ne 'false' -or
    $maps[0].HostFolder -ne (Join-Path $r 'inputs') -or $maps[1].HostFolder -ne (Join-Path $r 'receipts') -or
    !$xml.Configuration.LogonCommand.Command.Contains($hash)) { throw 'Invalid Sandbox configuration or fingerprint.' }
$dest=Join-Path $r ('preflight-'+[guid]::NewGuid().ToString('N').Substring(0,8))
$tree=Join-Path $dest 'input'
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::ExtractToDirectory($archive,$tree)
$py=Join-Path $tree 'runtime\python.exe'
$edition=Join-Path $dest 'edition'
$row=& $py -I -B (Join-Path $tree 'test\check_build.py') $tree $edition
if ($LASTEXITCODE -ne 0) {throw 'Rebuild failed.'}
$build=$row|ConvertFrom-Json
$http=& $py -I -B (Join-Path $tree 'test\http_smoke.py') (Join-Path $edition "versions\$($build.edition)\product") (Join-Path $dest 'projects')
if ($LASTEXITCODE -ne 0) {throw 'Isolated HTTP rehearsal failed.'}
$receipt=[ordered]@{scope='host offline-input rehearsal'; archiveSha256=$hash;build=$build;http=($http|ConvertFrom-Json);
   cleanGuestVerified=$false;twoGuestLogonsVerified=$false;utc=[datetime]::UtcNow.ToString('o')}
$receipt|ConvertTo-Json -Depth 9|Set-Content -LiteralPath (Join-Path $dest 'preflight.json') -Encoding utf8
$receipt|ConvertTo-Json -Depth 4

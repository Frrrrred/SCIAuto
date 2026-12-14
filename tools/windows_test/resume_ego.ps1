param([Parameter(Mandatory)][guid]$SandboxId,[Parameter(Mandatory)][string]$Config)
$ErrorActionPreference='Stop'
$root=(Get-Item -LiteralPath $Config).Directory.FullName
$maps=([xml](Get-Content -LiteralPath $Config -Raw)).Configuration.MappedFolders.MappedFolder
if($maps.Count -ne 2 -or $maps[0].HostFolder -ne (Join-Path $root 'inputs') -or $maps[0].ReadOnly -ne 'true' -or $maps[1].HostFolder -ne (Join-Path $root 'receipts')) {
    throw 'Dedicated test mappings do not match this configuration.'
}
$product=(Get-Item -LiteralPath "$PSScriptRoot\..\..").FullName
$helpers=Get-Content -LiteralPath "$PSScriptRoot\visit-helpers.json" -Raw | ConvertFrom-Json
$catalog=@()
foreach($entry in $helpers.PSObject.Properties) {
    $source=Join-Path $product $entry.Value
    $hash=(Get-FileHash -LiteralPath $source).Hash
    $stored="$hash-$($entry.Name)"
    $copy=Join-Path $maps[0].HostFolder $stored
    if (!(Test-Path -LiteralPath $copy)) { [IO.File]::Copy($source,$copy,$false) }
    if ((Get-FileHash -LiteralPath $copy).Hash -ne $hash) { throw 'Changed validator copy.' }
    $catalog+=@{name=$entry.Name;stored=$stored;sha256=$hash}
}
$manifest=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $catalog -Compress)))
$attempt=[guid]::NewGuid().ToString('N')
$guest=@'
$ErrorActionPreference='Stop'
$tree='C:\SCIAutoTest\input'
$parent='C:\SCIAutoResults'
$helpers=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('MANIFEST_HERE')) | ConvertFrom-Json
if (!(Test-Path "$parent\http.json")){exit 2}
$work="C:\SCIAutoTest\visit-ID_HERE"
$out="$parent\visits\ID_HERE"
[void][IO.Directory]::CreateDirectory($work)
[void][IO.Directory]::CreateDirectory($out)
foreach($entry in $helpers) {
    $src=Join-Path 'C:\SCIAutoInput' $entry.stored
    $dest=Join-Path $work $entry.name
    [IO.File]::Copy($src,$dest,$false)
    if ((Get-FileHash -LiteralPath $dest).Hash -ne $entry.sha256) {exit 2}
}
Copy-Item -LiteralPath "$parent\http.json" -Destination $out
$argsList=@('-I','-B',"$work\ego_visit.py",$tree,'C:\SCIAutoTest\edition','C:\SCIAutoTest\http-projects',$out)
Push-Location $work
try {
    $ErrorActionPreference='Continue'
    & "$tree\runtime\python.exe" @argsList 2> "$work\error.txt" | Set-Content "$work\row.json" -Encoding utf8
    $exitCode=$LASTEXITCODE
} finally { $ErrorActionPreference='Stop'; Pop-Location }
if($exitCode -ne 0 -or !(Test-Path -LiteralPath "$out\guest-project.png")) {
    $errorText=(Get-Content -LiteralPath "$work\error.txt" -Encoding utf8 -Tail 16 | Out-String) -replace '(?i)#[A-Za-z0-9_-]{25,}','[local]'
    $errorText| Set-Content "$out\error.txt" -Encoding utf8
    exit 3
}
Copy-Item -LiteralPath "$work\row.json" -Destination "$out\guest-ego.json"
'@
$guest=$guest.Replace('ID_HERE',$attempt).Replace('MANIFEST_HERE',$manifest)
$encoded=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($guest))
& wsb exec --id $SandboxId --run-as ExistingLogin --command "powershell.exe -NoProfile -NonInteractive -EncodedCommand $encoded"
$dest=Join-Path $maps[1].HostFolder "visits\$attempt"
if(!(Test-Path "$dest\guest-ego.json")) {
    if(Test-Path "$dest\error.txt"){Get-Content "$dest\error.txt" -Tail 12}
    throw "GUI validation did not finish: $dest"
}
$row=Get-Content "$dest\guest-ego.json" -Raw |ConvertFrom-Json
$project=(Get-Content (Join-Path $maps[1].HostFolder 'http.json') -Raw|ConvertFrom-Json).project
if($row.title -ne 'SCIAuto' -or $row.route -ne ("/project/"+$project)){throw 'Unexpected guest project.'}
[ordered]@{attempt=$attempt;validators=$catalog;title=$row.title;route=$row.route;errors=@($row.errors);evidence=$dest}|ConvertTo-Json -Depth 5

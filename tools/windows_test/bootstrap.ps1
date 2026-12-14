param([Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{64}$')][string]$Expected)
$ErrorActionPreference = 'Stop'
$inputFolder = 'C:\SCIAutoInput'
$outFolder = 'C:\SCIAutoResults'
$guestRoot = 'C:\SCIAutoTest'
try {
    if ($env:USERNAME -ne 'WDAGUtilityAccount' -or !(Test-Path -LiteralPath $outFolder -PathType Container)) {
        throw 'This entry point runs inside the dedicated Windows Sandbox.'
    }
    if (Test-Path -LiteralPath $guestRoot) { throw 'The clean guest directory already exists.' }
    $archive = Join-Path $inputFolder 'candidate.zip'
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $Expected) { throw 'Input archive hash mismatch.' }
    New-Item -ItemType Directory -Path $guestRoot | Out-Null
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $tree = Join-Path $guestRoot 'input'
    [System.IO.Compression.ZipFile]::ExtractToDirectory($archive,$tree)
    & (Join-Path $tree 'test\guest.ps1') -GuestRoot $guestRoot -OutFolder $outFolder
    if (!$?) { throw 'Guest acceptance failed.' }
} catch {
    [ordered]@{status='failed'; error=$_.Exception.Message; utc=[datetime]::UtcNow.ToString('o')} |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $outFolder 'failure.json') -Encoding UTF8
    exit 1
}

param([Parameter(Mandatory)][ValidateSet('status','query','attach','detach')][string]$Action,
      [Parameter(Mandatory)][string]$Medium, [string]$ExpectedDevice)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$full = (Get-Item -LiteralPath $Medium).FullName
$disk = Get-DiskImage -ImagePath $full
if ($Action -eq 'status') {
    [pscustomobject]@{Backing=$disk.ImagePath; Device=$disk.DevicePath; Attached=[bool]$disk.Attached} | ConvertTo-Json -Compress
    return
}
if ($Action -eq 'attach') {
    if ($disk.Attached) { throw 'Target is already attached' }
    $disk = Mount-DiskImage -ImagePath $full -Access ReadOnly -NoDriveLetter -PassThru
}
try {
if (-not $disk.Attached) { throw 'Target is not attached' }
if ($disk.ImagePath -ne $full) { throw 'Backing path changed' }
if ($Action -eq 'detach') {
    if ($ExpectedDevice -and $disk.DevicePath -ne $ExpectedDevice) { throw 'Mounted device changed before detach' }
    Dismount-DiskImage -ImagePath $full
    if ((Get-DiskImage -ImagePath $full).Attached) { throw 'Target remains attached' }
    return
}
$volumes = @($disk | Get-Volume)
if ($volumes.Count -ne 1) { throw 'Expected one volume for this backing image' }
[pscustomobject]@{Backing=$disk.ImagePath; Device=$disk.DevicePath; Root=$volumes[0].Path;
    FileSystem=$volumes[0].FileSystem; DriveLetter=[string]$volumes[0].DriveLetter; Attached=[bool]$disk.Attached} | ConvertTo-Json -Compress
} catch {
    if ($Action -eq 'attach' -and $disk.ImagePath -eq $full -and $disk.Attached) {
        Dismount-DiskImage -ImagePath $full
    }
    throw
}

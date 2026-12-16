# Embedded verbatim in both native executables. The caller supplies only a base64 JSON request.
# Keep the elevated process independent of user modules, profiles, scripts and state files.
function Get-RuleName($kind, $program, $scope) {
    $key = $request.sid + '|' + $kind + '|' + $program.ToUpperInvariant() + '|' + $scope
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $hash = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($key))
        return 'SCIAuto.Loopback.v1.' + [BitConverter]::ToString($hash).Replace('-','').ToLowerInvariant()
    } finally { $sha.Dispose() }
}

function Test-Target($kind, $program, $scope) {
    if ($scope -notmatch '^[1-9][0-9]{0,4}$' -or [int]$scope -gt 65535) { return $false }
    if ($program -notmatch '^[A-Za-z]:\\' -or $program.Substring(2) -match '[<>:"|?*%\x00-\x1f]' -or
        [IO.Path]::GetFullPath($program) -ne $program) { return $false }
    $file = [IO.Path]::GetFileName($program)
    if ($kind -eq 'cc') { return $file -in 'cc-switch.exe','cc_switch.exe' }
    if ($kind -eq 'docker') { return ($file -eq 'com.docker.backend.exe' -and [int]$scope -ge 1024) }
    return ($kind -in 'bridge','local' -and $file -eq 'python.exe' -and ($kind -ne 'bridge' -or [int]$scope -ge 1024))
}

function Test-Listener {
    $p = Get-Process -Id $request.pid -ErrorAction SilentlyContinue
    if (!$p -or $p.Path -ne $request.program -or $p.StartTime.ToFileTimeUtc().ToString() -ne $request.started) { return $false }
    $path = $p.Path
    if ([IO.DriveInfo]::new([IO.Path]::GetPathRoot($path)).DriveType -ne 'Fixed') { return $false }
    while ($path) {
        if ([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint) { return $false }
        $path = [IO.Path]::GetDirectoryName($path)
    }
    if ($request.kind -eq 'bridge' -and $request.recordedPort -ne $request.port) {
        $ports = @(Get-NetTCPConnection -State Listen -OwningProcess $p.Id -LocalAddress '127.0.0.1' -ErrorAction SilentlyContinue)
        if ($ports.Count -ne 1) { return $false }
    }
    $tcp = @(Get-NetTCPConnection -State Listen -LocalPort $request.port -LocalAddress '127.0.0.1' -ErrorAction SilentlyContinue)
    return ($tcp.Count -eq 1 -and $tcp[0].OwningProcess -eq $p.Id -and !$p.HasExited)
}

function Test-ConnectionLocal {
    $client = [Net.Sockets.TcpClient]::new()
    try {
        $task = $client.ConnectAsync([Net.IPAddress]::Loopback, [int]$request.port)
        return ($task.Wait(1200) -and $client.Connected)
    } catch { return $false }
    finally { $client.Dispose() }
}

function Test-Client {
    # Require the original desktop process to check the same listener before committing.
    if ($request.ticket -notmatch '^[a-f0-9]{32}$') { return $false }
    $id = 'Local\SCIAuto.Loopback.' + $request.ticket
    $ready = [Threading.EventWaitHandle]::OpenExisting($id)
    try {
        $verified = [Threading.EventWaitHandle]::OpenExisting($id + '.ok')
        try {
            $null = $ready.Set()
            return $verified.WaitOne(6000)
        } finally { $verified.Dispose() }
    } finally { $ready.Dispose() }
}

function Get-Owned($rule) {
    if (!$rule -or $rule.Group -ne 'SCIAuto.Loopback.v1' -or $rule.Description -notmatch '^SCIAuto\.Loopback\.v1\.(cc|bridge|local|docker)$' -or
        $rule.Direction -ne 'Inbound' -or $rule.Action -ne 'Allow' -or $rule.Enabled -ne 'True' -or
        $rule.Profile -ne 'Any' -or $rule.EdgeTraversalPolicy -ne 'Block') { return }
    $kind = $Matches[1]
    $address = Get-NetFirewallAddressFilter -AssociatedNetFirewallRule $rule
    $port = Get-NetFirewallPortFilter -AssociatedNetFirewallRule $rule
    $app = Get-NetFirewallApplicationFilter -AssociatedNetFirewallRule $rule
    $program = [string]$app.Program
    $scope = [string]$port.LocalPort
    if ([string]$address.LocalAddress -ne '127.0.0.1' -or [string]$address.RemoteAddress -ne '127.0.0.1' -or
        $port.Protocol -ne 'TCP' -or [string]$port.RemotePort -ne 'Any' -or !(Test-Target $kind $program $scope) -or
        $rule.DisplayName -ne "SCIAuto $kind TCP $scope" -or $rule.Name -cne (Get-RuleName $kind $program $scope)) { return }
    return @{ kind=$kind; program=$program; port=[int]$scope; scope=$scope; name=$rule.Name }
}

function Find-Rule($name, $store = 'PersistentStore') {
    Get-NetFirewallRule -PolicyStore $store -Name 'SCIAuto.Loopback.v1.*' | Where-Object { $_.Name -eq $name }
}

function Undo-Rule($name) {
    $rule = Find-Rule $name
    if (!(Get-Owned $rule)) { return $false }
    Remove-NetFirewallRule -InputObject $rule -Confirm:$false
    return !(Find-Rule $name)
}

function Invoke-LoopbackPolicy {
    if ($request.sid -ne [Security.Principal.WindowsIdentity]::GetCurrent().User.Value) { return 15 }
    if ($request.action -eq 'list') {
        foreach ($rule in (Get-NetFirewallRule -PolicyStore PersistentStore -Name 'SCIAuto.Loopback.v1.*')) {
            $entry = Get-Owned $rule
            if ($entry) {
                $bytes = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $entry -Compress))
                [Console]::WriteLine([Convert]::ToBase64String($bytes))
            }
        }
        return 0
    }
    if (!(Test-Target $request.kind $request.program $request.scope) -or
        $request.scope -cne [string]$request.port) { return 15 }
    $name = Get-RuleName $request.kind $request.program $request.scope
    if ($request.action -eq 'remove') {
        if ($request.name -cne $name -or !(Get-Owned (Find-Rule $name))) { return 15 }
        if (Undo-Rule $name) { return 0 }
        return 14
    }
    if ($request.action -ne 'apply') { return 15 }
    if (!(Test-Listener)) { return 11 }
    if (Test-ConnectionLocal) { return 10 }
    if ((Find-Rule $name) -or (Find-Rule $name 'ActiveStore')) { return 12 }
    if (!(Test-Listener)) { return 11 }
    $settings = @{
        Name=$name; Group='SCIAuto.Loopback.v1'; Description=('SCIAuto.Loopback.v1.' + $request.kind)
        DisplayName=("SCIAuto " + $request.kind + " TCP " + $request.scope)
        Program=$request.program; LocalPort=$request.port; Protocol='TCP'; Direction='Inbound'; Action='Allow'
        LocalAddress='127.0.0.1'; RemoteAddress='127.0.0.1'; RemotePort='Any'; Profile='Any'
        EdgeTraversalPolicy='Block'; Enabled='True'; PolicyStore='PersistentStore'
    }
    $null = New-NetFirewallRule @settings
    try {
        if ((Get-Owned (Find-Rule $name)) -and (Get-Owned (Find-Rule $name 'ActiveStore'))) {
            foreach ($attempt in 1..3) {
                if (!(Test-Listener)) { break }
                if ((Test-ConnectionLocal) -and (Test-Listener)) {
                    if ((Test-Client) -and (Test-Listener)) { return 0 }
                    break
                }
                Start-Sleep -Milliseconds 250
            }
        }
    } catch { }
    try { if (Undo-Rule $name) { return 13 } } catch { }
    return 14
}

try {
    Import-Module NetSecurity,NetTCPIP -ErrorAction Stop
    exit (Invoke-LoopbackPolicy)
} catch { exit 16 }

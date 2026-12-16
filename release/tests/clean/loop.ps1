# GitHub-hosted only. Exercise the unmodified assembly from the public installer.
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:GITHUB_ACTIONS -ne 'true' -or
    $env:GITHUB_REPOSITORY -ne 'Frrrrred/SCIAuto' -or
    !$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Requires the isolated GitHub-hosted administrator and test harness'
}

$stateDir = "$env:LOCALAPPDATA\SCIAuto\state"
$desktop = Join-Path $env:LOCALAPPDATA 'Programs\SCIAuto\SCIAuto.exe'
$assembly = [Reflection.Assembly]::LoadFrom($desktop)
$static = [Reflection.BindingFlags]'NonPublic,Static'
$instance = [Reflection.BindingFlags]'NonPublic,Instance'
$runtime = $assembly.GetType('LoopbackRuntime',$true)
$policy = $assembly.GetType('LoopbackPolicy',$true)
$probe = $assembly.GetType('LoopbackProbe',$true)
$planner = $assembly.GetType('LoopbackRepair',$true).GetMethod('Plan',$static)
$connect = $probe.GetMethod('Connect',$static)
$owns = $probe.GetMethod('StillOwns',$static,$null,[type[]]@($assembly.GetType('LoopbackEndpoint',$true)),$null)
$execute = $policy.GetMethod('Execute',$static)
$list = $policy.GetMethod('List',$static)
$python = $assembly.GetType('ManagedPython',$true).GetMethod('Executable',$static).Invoke($null,@($stateDir))
if (!$python -or $runtime.GetMethod('Find',$static).Invoke($null,@($stateDir,$python)) -ne $python) {
    throw 'The installed diagnostic runtime failed its own file verification'
}
$blockName = 'SCIAuto.SandboxProbe.' + [Guid]::NewGuid().ToString('N')

function Assert-CleanPolicy {
    foreach ($store in 'PersistentStore','ActiveStore') {
        $rows = @(Get-NetFirewallRule -PolicyStore $store -Name 'SCIAuto.Loopback.v1.*','SCIAuto.SandboxProbe.*')
        if ($rows.Count) { throw "Unexpected SCIAuto test rules in $store" }
    }
    if ($list.Invoke($null,$null).Count -ne 0) { throw 'The installed policy still lists an entry' }
}

function Test-TestListener {
    if (!$owns.Invoke($null,@($endpoint))) { throw 'The listener changed ownership' }
    return $connect.Invoke($null,@($port))
}

function Remove-VerifiedAllow {
    $name = $plan.GetType().GetMethod('Fingerprint',$instance).Invoke($plan,$null)
    $rows = $list.Invoke($null,$null)
    Write-Output "Owned rule count=$($rows.Count)"
    if ($rows.Count -ne 1 -or $rows[0].name -cne $name -or $rows[0].kind -ne 'bridge' -or
        $rows[0].program -ne $python -or $rows[0].port -ne $port) {
        throw 'No unique, verified native rule for this test listener'
    }
    $rows[0].action = 'remove'
    $undo = $execute.Invoke($null,[object[]]@($rows[0].PSObject.BaseObject))
    if ($undo -ne 0) { throw "Native removal returned $undo" }
    Write-Output 'Native list, scope validation and removal passed'
}

function Invoke-BlockedTrial {
    $scope = @{
        Name=$blockName; DisplayName=$blockName; Direction='Inbound'; Action='Block'
        Program=$python; Protocol='TCP'; LocalPort=$port; PolicyStore='PersistentStore'
        LocalAddress='127.0.0.1'; RemoteAddress='127.0.0.1'; Enabled='True'
    }
    $block = New-NetFirewallRule @scope
    try {
        for ($i=0; $i -lt 5; $i++) {
            if (!(Test-TestListener)) { break }
            Start-Sleep -Milliseconds 350
        }
        if ($i -eq 5) {
            Write-Output 'SKIP rollback: temporary inbound block did not affect sandbox loopback'
            return
        }
        Write-Output 'Blocked connection confirmed on the same live listener'
        $result = $execute.Invoke($null,@($plan))
        Write-Output "Native repair under explicit block returned $result"
        if ($result -eq 0) { Remove-VerifiedAllow }
        if ($result -ne 13) { throw 'Expected native automatic rollback' }
        Write-Output 'PASS native automatic rollback'
    } finally {
        Remove-NetFirewallRule -InputObject $block -Confirm:$false
    }
}

Assert-CleanPolicy
$ctor = $runtime.GetConstructor($instance,$null,[type[]]@([string],[string]),$null)
$selfTest = $ctor.Invoke(@($stateDir,$python))
try {
    $endpoint = $runtime.GetField('Endpoint',$instance).GetValue($selfTest)
    $plan = $planner.Invoke($null,@($endpoint,$null))
    if (!$plan -or $plan.kind -ne 'bridge' -or $plan.program -ne $python -or
        $plan.port -lt 1024 -or $plan.port -gt 65535) { throw 'Unexpected diagnostic target' }
    $port = $plan.port
    $plan.action = 'apply'
    $healthy = Test-TestListener
    Write-Output "Pinned Python self-test port=$port baseline=$healthy"
    $result = $execute.Invoke($null,@($plan))
    Write-Output "Native initial check returned $result"
    if ($result -eq 0) {
        try {
            if (!(Test-TestListener)) { throw 'Native TCP verification failed' }
        } finally {
            Remove-VerifiedAllow
        }
    }
    if ($healthy) {
        if ($result -ne 10) { throw 'Healthy listener must not be modified' }
        Assert-CleanPolicy
        Write-Output 'PASS healthy listener did not acquire an allow rule'
        Invoke-BlockedTrial
        Assert-CleanPolicy
        if (!(Test-TestListener)) { throw 'Baseline connectivity not restored' }
        Write-Output 'PASS baseline connectivity restored'
    } elseif ($result -ne 0) {
        throw "Natural connection failure was not repaired: $result"
    } else {
        Write-Output 'PASS natural connection failure repaired and rule removed'
    }
} finally {
    $selfTest.Dispose()
    Assert-CleanPolicy
    if ($owns.Invoke($null,@($endpoint))) { throw 'Diagnostic listener did not stop' }
    Write-Output 'PASS listener stopped, persistent and active test rule counts both zero'
}

# A healthy Windows loopback may ignore explicit blocks. Exercise the unchanged
# installed repair code with a controlled application-level interruption as well.
function Test-ControlledListener([bool]$resume) {
    $info = [Diagnostics.ProcessStartInfo]::new($python, "-IB `"$PSScriptRoot\listener.py`"")
    if($resume){$info.Arguments += " " + $identity.User.Value}
    $info.UseShellExecute=$false
    $info.RedirectStandardError=$true
    $info.RedirectStandardOutput=$info.RedirectStandardInput=$true
    $info.CreateNoWindow=$true
    $p=[Diagnostics.Process]::Start($info)
    try {
        $line=$p.StandardOutput.ReadLineAsync()
        if(!$line.Wait(9000)){throw 'test listener startup timeout'}
        $port=[int]$line.Result
        $endpoint=$probe.GetMethod('Identity',$static).Invoke($null,@($p.Id))
        $endpoint.GetType().GetField('Kind',$instance).SetValue($endpoint,'bridge')
        $endpoint.GetType().GetField('Port',$instance).SetValue($endpoint,$port)
        $plan=$planner.Invoke($null,@($endpoint,$null))
        if(!$plan -or $plan.program -ne $python -or $port -lt 1024 -or (Test-TestListener)){throw 'controlled listener precondition failed'}
        $plan.action='apply'
        $result=$execute.Invoke($null,@($plan))
        if($p.HasExited){Write-Output "Listener ended: $($p.ExitCode) $($p.StandardError.ReadToEnd())"}
        Write-Output "Controlled listener resume=$resume native repair code=$result"
        if($result -eq 0){
            try {
                if(!$resume -or !(Test-TestListener)){throw 'unexpected repair'}
            } finally { Remove-VerifiedAllow }
        } elseif($resume -or $result -ne 13){throw 'unexpected rollback code'}
    } catch {
        Write-Output "Trial error at $($_.InvocationInfo.ScriptLineNumber) $($_.Exception.Message)"
        throw
    } finally {
        $p.StandardInput.Close()
        if(!$p.HasExited){$p.Kill()}
        $null=$p.WaitForExit(5000)
        $p.Dispose()
        Assert-CleanPolicy
    }
}
Test-ControlledListener $false
Test-ControlledListener $true
Write-Output 'PASS controlled connection failure, automatic rollback, receipt verification and explicit undo'

# Run in a fresh, noninteractive Windows PowerShell process. No real firewall cmdlets.
param([Parameter(Mandatory)] [string]$PolicyPath)
$ErrorActionPreference = 'Stop'
if (Get-Module NetSecurity) { throw 'Unsafe test host: NetSecurity already loaded.' }
$PSModuleAutoLoadingPreference = 'None'
Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Utility"
Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Management"
$source = [IO.File]::ReadAllText($PolicyPath)
$errors = $null
$tree = [Management.Automation.Language.Parser]::ParseInput($source, [ref]$null, [ref]$errors)
if ($errors) { throw $errors[0] }
foreach ($statement in $tree.EndBlock.Statements) {
    if ($statement -is [Management.Automation.Language.FunctionDefinitionAst]) {
        . ([ScriptBlock]::Create($statement.Extent.Text))
    }
}
if (-not (Get-Command Invoke-LoopbackPolicy -CommandType Function -ErrorAction Ignore)) {
    throw 'Missing loopback policy entry point.'
}

function Assert-Policy($ok, $detail) {
    if (-not $ok) { throw $detail }
}
function Assert-Result($expected, $detail) {
    $result = @(Invoke-LoopbackPolicy)
    if ($result.Count -ne 1 -or $result[0] -ne $expected) {
        throw "$detail - expected $expected, got $result"
    }
}
function Read-TestList {
    $request.action = 'list'
    $output = [IO.StringWriter]::new()
    $console = [Console]::Out
    try {
        [Console]::SetOut($output)
        Assert-Result 0 'Read rule inventory'
        foreach ($line in ($output.ToString().Trim() -split '\r?\n')) {
            if ($line) {
                ConvertFrom-Json -InputObject ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($line)))
            }
        }
    } finally {
        [Console]::SetOut($console)
        $output.Dispose()
    }
}
function Test-Listener { return $state.listening -and -not ($state.rule -and $state.rebound) }
function Test-ConnectionLocal {
    if ($state.rule -and $state.rebound) { $state.contactedWrongListener = $true }
    if ($state.rule -and $state.rebindDuringConnect) { $state.listening = $false }
    if ($state.rebindBeforeWrite) { $state.listening = $false }
    return $state.reachable -or ($state.rule -and $state.effective)
}
function Test-Client { return !$state.clientBlocked }
function Start-Sleep {}
function Reset-Fixture {
    $script:request = [PSCustomObject]@{
        action='apply'; kind='cc'; program='C:\Example App\cc-switch.exe'
        port=32987; scope='32987'; pid=14330; started='133614149012345678'
        sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value; name=''
    }
    $script:state = @{
        rule=$null; created=0; removed=0; listening=$true; reachable=$false; effective=$true
    }
}
function New-NetFirewallRule {
    [CmdletBinding()]
    param($Name, $DisplayName, $Group, $Description, $PolicyStore, $Enabled, $Profile, $Direction,
        $Action, $Program, $EdgeTraversalPolicy, $Protocol, $LocalAddress, $RemoteAddress,
        $LocalPort, $RemotePort = 'Any')
    if ($state.rule) { throw 'Cannot overwrite an existing rule' }
    $state.created++
    $state.rule = [PSCustomObject]@{
        Name=$Name; DisplayName=$DisplayName; Group=$Group; Description=$Description
        Enabled=$Enabled; Profile=$Profile; Direction=$Direction; Action=$Action
        Program=$Program; EdgeTraversalPolicy=$EdgeTraversalPolicy; Protocol=$Protocol
        LocalAddress=$LocalAddress; RemoteAddress=$RemoteAddress; LocalPort=$LocalPort; RemotePort=$RemotePort
    }
    $state.rule
}
function Get-NetFirewallRule {
    [CmdletBinding()]
    param($Name='*', $PolicyStore, $Group='*')
    if ($PolicyStore -eq 'ActiveStore' -and $state.inactive) { return }
    if ($state.rule -and $state.rule.Name -like $Name -and $state.rule.Group -like $Group) {
        $state.rule
    }
}
function Get-NetFirewallPortFilter($AssociatedNetFirewallRule) {
    $AssociatedNetFirewallRule | Select-Object Protocol, LocalPort, RemotePort
}
function Get-NetFirewallAddressFilter($AssociatedNetFirewallRule) {
    $AssociatedNetFirewallRule | Select-Object LocalAddress, RemoteAddress
}
function Get-NetFirewallApplicationFilter($AssociatedNetFirewallRule) {
    $AssociatedNetFirewallRule | Select-Object Program
}
function Remove-NetFirewallRule {
    [CmdletBinding(SupportsShouldProcess)]
    param($InputObject)
    if (-not $state.rule -or -not [object]::ReferenceEquals($state.rule, $InputObject)) {
        throw 'Non-specific removal'
    }
    if ($state.denyRemoval) { throw 'Simulated permission failure' }
    $state.removed++
    $state.rule = $null
}

Reset-Fixture
$state.reachable = $true
Assert-Result 10 'Already reachable'
$state.listening = $false
$state.reachable = $false
Assert-Result 11 'Changed listener'
Assert-Policy ($state.created -eq 0) 'No permission for reachable or changed targets'
Reset-Fixture
$state.rebindBeforeWrite = $true
Assert-Result 11 'Port changed owners before write'
Assert-Policy ($state.created -eq 0) 'Granted stale permission after initial listener check'
Reset-Fixture
foreach ($badScope in @('Any', '32987-32990', '32988', '*')) {
    $request.scope = $badScope
    Assert-Result 15 "Invalid scope $badScope"
}
Assert-Policy ($state.created -eq 0) 'No broader or unrelated ports'
foreach ($invalid in @(
    @{port=0; scope='0'}, @{port=65536; scope='65536'}, @{sid='S-1-0-0'},
    @{program='\\share.invalid\app\cc-switch.exe'}, @{program='C:\wrong\python.exe'},
    @{program='C:\*\cc-switch.exe'}, @{program='C:\app\..\cc-switch.exe'},
    @{kind='local'}, @{kind='unknown'}, @{action='reset'}
)) {
    Reset-Fixture
    foreach ($key in $invalid.Keys) { $request.$key = $invalid[$key] }
    Assert-Result 15 "Disallowed request $($invalid.Keys)"
    Assert-Policy ($state.created -eq 0 -and $state.removed -eq 0) 'Invalid request mutated policy'
}
Reset-Fixture
Assert-Result 0 'Expected a single verified rule'
$rule = $state.rule
Assert-Policy ($rule.Program -eq $request.program -and $rule.LocalPort -eq $request.scope) 'Wrong path or port.'
Assert-Policy ($rule.LocalAddress -eq '127.0.0.1' -and $rule.RemoteAddress -eq '127.0.0.1') 'Non-loopback permission.'
Assert-Policy ($rule.Protocol -eq 'TCP' -and $rule.Direction -eq 'Inbound' -and $rule.Action -eq 'Allow') 'Incorrect traffic.'
Assert-Policy ($rule.Group -eq 'SCIAuto.Loopback.v1' -and $rule.EdgeTraversalPolicy -eq 'Block') 'Wrong group or edge policy.'
$state.effective = $false
Assert-Result 12 'Do not duplicate an ineffective existing rule'
Assert-Policy ($state.created -eq 1 -and $state.removed -eq 0) 'Do not replace previous rules'
$originalName = $rule.Name
$rule.Name = 'SCIAuto.Loopback.v1.' + ('0' * 64)
Assert-Policy (@(Read-TestList).Count -eq 0) 'Hide rules with a different owner or path hash'
$rule.Name = $originalName
$request.action = 'remove'
$request.name = $rule.Name
$state.listening = $false
foreach ($property in @('Group','Name','DisplayName','Description','Enabled','Direction','Profile','EdgeTraversalPolicy',
                        'Program','Protocol','LocalPort','RemotePort','LocalAddress','RemoteAddress','Action')) {
    $saved = $rule.$property
    $rule.$property = 'changed'
    Assert-Result 15 "Preserve changed $property"
    Assert-Policy ($state.removed -eq 0) "Removed altered rule ($property)"
    $rule.$property = $saved
}
Assert-Result 0 'Expected rollback with no active process'
Assert-Policy ($state.removed -eq 1 -and -not $state.rule) 'Exact rule was not removed'
foreach ($kind in @('cc','bridge','local','docker')) {
    Reset-Fixture
    $request.kind = $kind
    $file = if ($kind -eq 'cc') { 'cc_switch.exe' } elseif ($kind -eq 'docker') { 'com.docker.backend.exe' } else { 'python.exe' }
    $request.program = "D:\研究组 O'Brien\$file"
    Assert-Result 0 "Apply for $kind"
    $state.listening = $false
    $inventory = @(Read-TestList)
    Assert-Policy ($inventory.Count -eq 1) 'Inventory must include exactly the owned rule'
    $saved = $inventory[0]
    Assert-Policy ($saved.program -ceq $request.program -and $saved.port -eq $request.port -and
        $saved.kind -eq $kind -and $saved.name -eq $state.rule.Name) 'Round trip through inventory'
    $script:request = [PSCustomObject]@{
        action='remove'; sid=$request.sid; name=$saved.name; kind=$saved.kind; program=$saved.program
        port=$saved.port; scope=$saved.scope
    }
    Assert-Result 0 'Rollback from inventory without original PID or startup timestamp'
    Assert-Policy (@(Read-TestList).Count -eq 0) 'Removed rule still listed'
}
foreach ($failure in @('unreachable','rebound','rebindDuringConnect','inactive','clientBlocked')) {
    Reset-Fixture
    $state.effective = $failure -ne 'unreachable'
    $state[$failure] = $true
    Assert-Result 13 "Rollback required for $failure"
    Assert-Policy (-not $state.contactedWrongListener) 'Do not connect to a known replacement listener'
    Assert-Policy ($state.created -eq 1 -and $state.removed -eq 1 -and -not $state.rule) 'Incomplete rollback'
}
Reset-Fixture
$state.effective = $false
$state.denyRemoval = $true
Assert-Result 14 'Manual intervention required when automatic removal fails'
Assert-Policy ($null -ne $state.rule) 'Do not claim rollback succeeded'
'PASS loopback policy'

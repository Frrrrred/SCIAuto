$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
if($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:GITHUB_REPOSITORY -ne 'Frrrrred/SCIAuto'){throw 'hosted runner only'}
$outDir=Join-Path $env:RUNNER_TEMP 'receipts'
New-Item -Type Directory -Path $outDir | Out-Null
function Write-Proof([string]$s){Add-Content -LiteralPath "$outDir\steps.txt" -Value ((Get-Date -Format HH:mm:ss)+' '+$s) -Encoding UTF8}
function Invoke-Guest([string]$bin, [string[]]$opts,[int]$timeout=100) {
 $p=Start-Process -FilePath $bin -ArgumentList $opts -PassThru -WindowStyle Hidden
 if(!$p.WaitForExit(1000*$timeout)){throw "timeout $($opts[0])"}
 Write-Proof "$($opts[0]) $($opts[2]) exit=$($p.ExitCode)"
 return $p.ExitCode
}
function Assert-Guest([string]$bin, [string[]]$opts){if((Invoke-Guest $bin $opts) -ne 0){throw "unexpected exit $($opts[0])"}}
function Get-Asset([string]$url,[string]$save,[string]$sha) {
 if(!(Test-Path -LiteralPath $save) -or (Get-FileHash $save).Hash -ne $sha){
   & curl.exe --fail --location --connect-timeout 12 --max-time 130 --max-filesize 42000000 --silent --output $save $url
   Write-Proof "GitHub download $save curl=$LASTEXITCODE"
 }
 if(!(Test-Path -LiteralPath $save) -or (Get-FileHash $save).Hash -ne $sha){throw "download/hash $save"}
 Write-Proof "verified $save bytes=$((Get-Item $save).Length)"
}
$homeDir=Join-Path $env:LOCALAPPDATA 'Programs\SCIAuto'
$app=Join-Path $homeDir 'SCIAuto.exe'
$stateDir=Join-Path $env:LOCALAPPDATA 'SCIAuto\state'
$setup='C:\setup-r9.exe'
function Invoke-NewInstall {
 if((Test-Path $app) -or (Test-Path $stateDir) -or (Test-Path "$env:USERPROFILE\.cc-switch")){throw 'not empty'}
 Write-Proof "SCIAuto and CC Switch initially absent; OS=$([Environment]::OSVersion.Version); webview=$([bool](Test-Path 'C:\Program Files (x86)\Microsoft\EdgeWebView\Application'))"
 Get-Asset 'https://github.com/Frrrrred/SCIAuto/releases/latest/download/SCIAuto-1.0.0-windows-x64-offline.exe' $setup '85e04c4745b3d343805e83cef2da537fe5e2491a65b50d6601722f05c8cb7df5'
 Assert-Guest $setup @('--quiet')
 if(!(Test-Path $app)){throw 'install missing'}
 $manifest=Get-Content "$homeDir\components.json" -Raw|ConvertFrom-Json
 if($manifest.distributionCommit -ne '1e5d0dad3253732d22b5f4ff8031761b4d73f07a'){throw 'identity'}
 Write-Proof "installed $($manifest.distributionCommit)"
}
function Get-Python {
 $asm=[Reflection.Assembly]::LoadFrom($app)
 $fn=$asm.GetType('ManagedPython',$true).GetMethod('Prepare',[Reflection.BindingFlags]'NonPublic,Static')
 $py=$fn.Invoke($null,@($homeDir,$stateDir,[Action[string]]{param($s)},$true,$null,[Threading.CancellationToken]::None,$null))
 if(!(Test-Path -LiteralPath $py)){throw 'runtime'}
 $version=& $py -IB --version
 Write-Proof "offline runtime $version"
 return $py
}
function Test-Desktop {
 $port=58391
 $py=Get-Python
 Assert-Guest $app @('--configure','--quiet','--mode=local-python',"--python=$py","--port=$port",'--library=C:\Synthetic')
 Assert-Guest $app @('--check')
 $client=New-Object Net.WebClient
 $client.Proxy=$null
 if($client.DownloadString("http://127.0.0.1:$port/") -notmatch 'sciauto-boot'){throw 'home'}
 Write-Proof 'workbench home passed'
 Assert-Guest $app @('--tray-self-test')
 Assert-Guest $app @('--window-self-test')
 Assert-Guest $app @('--stop')
 $tcp=[Net.Sockets.TcpClient]::new()
 try{$t=$tcp.ConnectAsync('127.0.0.1',$port);try{$null=$t.Wait(1800)}catch{};if($tcp.Connected){throw 'still listening'}}finally{$tcp.Dispose()}
 Write-Proof 'desktop stop and port release passed'
 & $py -IB "$PSScriptRoot\offline_suite.py" $homeDir > "$outDir\scientific.txt" 2>&1
 if($LASTEXITCODE -ne 0){throw 'MCP check'}
 Write-Proof 'MCP and computation passed'
 Assert-Guest $app @('--configure','--quiet','--mode=local-docker','--defer-build',"--python=$py","--port=$port",'--library=C:\Synthetic')
 $profile=Get-Content "$stateDir\setup-profile.json" -Raw|ConvertFrom-Json
 if($profile.roles.Count -ne 4 -or $profile.imagesBuilt -or $profile.port -ne $port){throw 'deferred mode mismatch'}
 Write-Proof 'deferred Docker mode verified'
}
function Test-RealCC {
 $py=Get-Python
 Get-Asset 'https://github.com/farion1231/cc-switch/releases/download/v4.0.56/CC-Switch-v4.0.56-Windows-Portable.zip' 'C:\cc.zip' 'b9b50f66622f77b6a526099039c97c9b6670b3c7ef399333f3ee4e510d5feb67'
 if(!(Test-Path C:\CCLab)){Expand-Archive -LiteralPath 'C:\cc.zip' -DestinationPath 'C:\CCLab'}
 $exe=@(Get-ChildItem C:\CCLab -Recurse -Filter cc-switch.exe)
 if($exe.Count -ne 1){throw 'exe'}
 $p=Start-Process -FilePath $py -WindowStyle Hidden -ArgumentList @('-IB','-X','utf8',"$PSScriptRoot\cc_real.py",$homeDir,$exe[0].FullName) -PassThru -RedirectStandardOutput "$outDir\real.txt" -RedirectStandardError "$outDir\real-error.txt"
 if(!$p.WaitForExit(210000)){throw 'CC timeout'}
 if($p.ExitCode -ne 0){throw 'CC real test'}
 Write-Proof 'real CC and synthetic provider passed'
}
function Invoke-Stage([string]$label,[scriptblock]$fn){
 Write-Proof "start $label"
 try{ & $fn;Write-Proof "complete $label" }catch{Write-Proof ("FAIL $label line="+$_.InvocationInfo.ScriptLineNumber+' '+$_.Exception.Message.Substring(0,[Math]::Min(180,$_.Exception.Message.Length)))}
}
function Test-Loop { $null=Get-Python; & "$PSScriptRoot\loop.ps1" > "$outDir\loop.txt" }
function Test-Probe {
 $asm=[Reflection.Assembly]::LoadFrom($app)
 $type=$asm.GetType('LoopbackProbe',$true)
 $flags=[Reflection.BindingFlags]'NonPublic,Static'
 $listeners=$type.GetMethod('Discover',$flags).Invoke($null,@($stateDir))
 foreach($l in $listeners){
  $row=$asm.GetType('LoopbackRepair',$true).GetMethod('Plan',$flags).Invoke($null,@($l,$null))
  if(!$row){Write-Proof 'listener not eligible for repair';continue}
  $ok=$type.GetMethod('Connect',$flags).Invoke($null,@($row.port))
  Write-Proof "probe kind=$($row.kind) pid=$($row.pid) port=$($row.port) program=$(Split-Path $row.program -Leaf) reachable=$ok"
 }
}
if ($MyInvocation.InvocationName -ne '.') {
 if(!(Test-Path $app)){Invoke-Stage install {Invoke-NewInstall}}
 if(Test-Path $app){
  Invoke-Stage desktop {Test-Desktop}
  Invoke-Stage loopback {Test-Loop}
  Invoke-Stage cc {Test-RealCC}
  Invoke-Stage probe {Test-Probe}
 }
 Write-Proof 'end of pass'
 foreach($name in 'steps','loop','real','real-error','scientific'){
  if(Test-Path "$outDir\$name.txt"){Get-Content "$outDir\$name.txt"}
 }
 $results=Get-Content "$outDir\steps.txt" -Raw
 if($results -match 'FAIL ' -or $results -notmatch 'probe kind=cc .*reachable=True' -or $results -notmatch 'complete cc'){throw 'Windows acceptance incomplete'}
}

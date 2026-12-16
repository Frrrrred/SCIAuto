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
$homeDir="$env:LOCALAPPDATA\Programs\SCIAuto"
$app=Join-Path $homeDir 'SCIAuto.exe'
$stateDir="$env:LOCALAPPDATA\SCIAuto\state"
$setup='C:\setup-r10.exe'
function Invoke-NewInstall {
 if((Test-Path $app) -or (Test-Path $stateDir) -or (Test-Path "$env:USERPROFILE\.cc-switch")){throw 'not empty'}
 Write-Proof "SCIAuto and CC Switch initially absent; OS=$([Environment]::OSVersion.Version); webview=$([bool](Test-Path 'C:\Program Files (x86)\Microsoft\EdgeWebView\Application'))"
 Get-Asset 'https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r10/SCIAuto-1.0.0-windows-x64-offline.exe' $setup '39c70048872c23bbad9321f26aa4af69cd4a42777cd4986bc93faf1f563b2068'
 Assert-Guest $setup @('--quiet')
 if(!(Test-Path $app)){throw 'install missing'}
 $manifest=Get-Content "$homeDir\components.json" -Raw|ConvertFrom-Json
 if($manifest.distributionCommit -ne '4cfd38eac67664a39179fc1e90615b98131ed70d'){throw 'identity'}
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
 $window = & $app --window-self-test | Out-String
 $windowCode=$LASTEXITCODE
 if($windowCode -ne 0 -or !($window|ConvertFrom-Json).ok){
  Write-Proof "window diagnostic exit=$windowCode detail=$($window.Substring(0,[Math]::Min(300,$window.Length)))"
  throw 'window self test'
 }
 Write-Proof 'desktop window self test passed'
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
 & $py -IB -X utf8 "$PSScriptRoot\cc_real.py" $homeDir $exe[0].FullName > "$outDir\real.txt" 2> "$outDir\real-error.txt"
 if($LASTEXITCODE -ne 0 -or !(Select-String -LiteralPath "$outDir\real.txt" -SimpleMatch '"event": "PASS"')){throw "CC real test $LASTEXITCODE"}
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

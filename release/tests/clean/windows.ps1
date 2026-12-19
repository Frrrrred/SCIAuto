$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
if($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:GITHUB_REPOSITORY -ne 'Frrrrred/SCIAuto'){throw 'hosted runner only'}
$outDir=Join-Path $env:RUNNER_TEMP 'receipts'
New-Item -Type Directory -Path $outDir | Out-Null
function Write-Proof([string]$s){Add-Content -LiteralPath "$outDir\steps.txt" -Value ((Get-Date -Format HH:mm:ss)+' '+$s) -Encoding UTF8}
function Write-Check([string]$name){Add-Content -LiteralPath "$env:RUNNER_TEMP\windows.events" -Value $name -Encoding ASCII}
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
$setup=Join-Path $env:SCIAUTO_TEST_PACKAGES 'SCIAuto-1.0.0-windows-x64-offline.exe'
function Invoke-NewInstall {
 if((Test-Path $app) -or (Test-Path $stateDir) -or (Test-Path "$env:USERPROFILE\.cc-switch")){throw 'not empty'}
 Write-Proof "SCIAuto and CC Switch initially absent; OS=$([Environment]::OSVersion.Version); webview=$([bool](Test-Path 'C:\Program Files (x86)\Microsoft\EdgeWebView\Application'))"
 & python -IB "$PSScriptRoot\check_portables.py" $env:SCIAUTO_TEST_PACKAGES
 if($LASTEXITCODE -ne 0){throw 'distribution digest'}
 Write-Check 'bothPayloads'
 Assert-Guest $setup @('--quiet')
 if(!(Test-Path $app)){throw 'install missing'}
 $manifest=Get-Content "$homeDir\components.json" -Encoding UTF8 -Raw|ConvertFrom-Json
 if($manifest.distributionCommit -ne $env:GITHUB_SHA -or $manifest.applicationCommit -ne $env:GITHUB_SHA){throw 'identity'}
 Write-Proof "installed $($manifest.distributionCommit)"
 Write-Check 'emptyInstall'
}
function Get-Python {
 $py=Join-Path $stateDir 'runtimes\python-3.13.17\python.exe'
 if(!(Test-Path -LiteralPath $py)){throw 'runtime'}
 $version=& $py -IB --version
 Write-Proof "offline runtime $version"
 return $py
}
function Test-Desktop {
 # Only public options. Never pass a development interpreter to first launch.
 Assert-Guest $app @('--configure','--quiet','--mode=local-python')
 $profileFile=Join-Path $stateDir 'setup-profile.json'
 $profile=Get-Content $profileFile -Encoding UTF8 -Raw|ConvertFrom-Json
 $port=$profile.port
 $py=Get-Python
 if($profile.mode -ne 'local-python' -or $profile.basePython -ne $py){throw 'unexpected base interpreter'}
 $venv=Join-Path $env:LOCALAPPDATA 'SCIAuto\venv\Scripts\python.exe'
 if($profile.venvPython -ne $venv){throw 'unexpected workbench environment'}
 $firstHash=(Get-FileHash -LiteralPath $profileFile).Hash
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
 Write-Check 'window'
 Assert-Guest $app @('--stop')
 $tcp=[Net.Sockets.TcpClient]::new()
 try{$t=$tcp.ConnectAsync('127.0.0.1',$port);try{$null=$t.Wait(1800)}catch{};if($tcp.Connected){throw 'still listening'}}finally{$tcp.Dispose()}
 Write-Proof 'desktop stop and port release passed'
 Assert-Guest $app @('--check')
 if($client.DownloadString("http://127.0.0.1:$port/") -notmatch 'sciauto-boot' -or
    (Get-FileHash -LiteralPath $profileFile).Hash -ne $firstHash){throw 'cold restart mismatch'}
 Assert-Guest $app @('--stop')
 Write-Check 'restart'
 & $venv -IB -X utf8 "$PSScriptRoot\offline_suite.py" $homeDir > "$outDir\scientific.txt" 2>&1
 if($LASTEXITCODE -ne 0){throw 'MCP check'}
 if(!(Select-String -LiteralPath "$outDir\scientific.txt" -SimpleMatch 'offline capabilities verified')){throw 'no offline proof'}
 Write-Check 'offlinePython'
 Write-Proof 'MCP and computation passed'
 & python -IB -X utf8 "$PSScriptRoot\baseline.py" "$env:RUNNER_TEMP\inputs" $py $homeDir
 if($LASTEXITCODE -ne 0){throw 'R13 workspace upgrade failed'}
 Write-Proof 'verified Python workspace upgrade from pinned R13 source'
 Write-Check 'upgradeR13'
 & $py -IB -X utf8 "$PSScriptRoot\science.py" $homeDir $stateDir --wheels "$env:RUNNER_TEMP\science-wheels" --events "$env:RUNNER_TEMP\windows.events"
 if($LASTEXITCODE -ne 0){throw 'desktop science selection'}
 Assert-Guest $app @('--configure','--quiet','--mode=local-docker','--defer-build',"--python=$py","--port=$port",'--library=C:\Synthetic')
 $profile=Get-Content "$stateDir\setup-profile.json" -Encoding UTF8 -Raw|ConvertFrom-Json
 if($profile.roles.Count -ne 4 -or $profile.imagesBuilt -or $profile.port -ne $port){throw 'deferred mode mismatch'}
 Write-Proof 'deferred Docker mode verified'
 Write-Check 'deferredDocker'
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
 Write-Check 'ccSwitch'
}
function Invoke-Stage([string]$label,[scriptblock]$fn){
 Write-Proof "start $label"
 try{ & $fn;Write-Proof "complete $label" }catch{Write-Proof ("FAIL $label line="+$_.InvocationInfo.ScriptLineNumber+' '+$_.Exception.Message.Substring(0,[Math]::Min(180,$_.Exception.Message.Length)))}
}
function Test-Loop {
 $null=Get-Python
 & "$PSScriptRoot\loop.ps1" > "$outDir\loop.txt"
 if(!(Select-String -LiteralPath "$outDir\loop.txt" -SimpleMatch 'PASS controlled connection')){throw 'loopback proof'}
 Write-Check 'loopback'
}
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
 Invoke-NewInstall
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
 $results=Get-Content "$outDir\steps.txt" -Encoding UTF8 -Raw
 if($results -match 'FAIL ' -or $results -notmatch 'probe kind=cc .*reachable=True' -or $results -notmatch 'complete cc'){throw 'Windows acceptance incomplete'}
 Write-Check 'ccProbe'
}

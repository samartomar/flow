param(
    [string]$Installer = './Flow-Setup.exe',
    [switch]$CheckRollback
)

$ErrorActionPreference = 'Stop'
$testDir = Join-Path ([IO.Path]::GetTempPath()) ("Flow install smoke " + [guid]::NewGuid())
$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'Flow.lnk'
$installed = 'HKCU:/Software/Microsoft/Windows/CurrentVersion/Uninstall/SamarTomar.Flow_is1'
if ((Test-Path $shortcut) -or (Test-Path $installed)) {
    throw "The installer smoke test needs a Windows account without an existing Flow installation"
}

function Install-Flow([string]$SetupPath = $Installer, [string]$TestProfile) {
    $options = @{}
    if ($TestProfile) { $options.Environment = @{ USERPROFILE = $TestProfile } }
    $setup = Start-Process -FilePath $SetupPath -Wait -PassThru -WindowStyle Hidden @options `
        -ArgumentList "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=`"$testDir`""
    if ($setup.ExitCode -ne 0) { throw "Setup exited with code $($setup.ExitCode)" }
}

function Test-FlowRollback {
    $scratch = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ("flow-rollback-" + [guid]::NewGuid()))
    try {
        $previous = Join-Path $scratch.FullName 'Flow-Setup.exe'
        Invoke-WebRequest -Uri 'https://github.com/samartomar/flow/releases/download/v0.8.4/Flow-Setup.exe' -OutFile $previous
        if ((Get-FileHash $previous).Hash -ne '6ef68b3c3eb762994b4581599d68b50cf55ba997fa0e8ca98cc2c7ed8561f3bf') {
            throw 'Published v0.8.4 installer failed SHA-256 verification'
        }

        $data = New-Item -ItemType Directory -Path (Join-Path $scratch.FullName '.flow')
        Set-Content "$data/profile.json" '{"schema":1,"words_dictated":237,"dictated_ms":60000,"history":"keep"}'
        Set-Content "$data/history.jsonl" '{"id":"example","kind":"dictated","text":"Disposable sample","at":1700000000}'
        $before = (Get-ChildItem $data -File | Get-FileHash).Hash
        $exe = Join-Path $testDir 'flow.exe'
        $candidateHash = (Get-FileHash $exe).Hash
        Install-Flow $previous -TestProfile $scratch.FullName
        $previousHash = (Get-FileHash $exe).Hash
        if ($previousHash -eq $candidateHash) { throw 'Setup did not replace the candidate' }

        foreach ($phase in 'Baseline', 'Upgrade', 'Rollback', 'Restore candidate') {
            $useCandidate = $phase -in 'Upgrade', 'Restore candidate'
            if ($useCandidate) { Install-Flow -TestProfile $scratch.FullName }
            if ($phase -eq 'Rollback') { Install-Flow $previous -TestProfile $scratch.FullName }
            $expected = if ($useCandidate) { $candidateHash } else { $previousHash }
            if ((Get-FileHash $exe).Hash -ne $expected) { throw "$phase installed the wrong executable" }
            $output = Join-Path $scratch.FullName "$phase.txt"
            $app = Start-Process -FilePath $exe -ArgumentList '--stats' -WindowStyle Hidden -PassThru `
                -Environment @{ USERPROFILE = $scratch.FullName } -RedirectStandardOutput $output
            if (!$app.WaitForExit(30000)) {
                $app.Kill($true)
                throw "$phase did not exit after reading the profile"
            }
            if ($app.ExitCode -ne 0 -or !(Select-String -LiteralPath $output -Pattern 'words all time: 237' -Quiet)) {
                throw "$phase failed to read the disposable profile"
            }
            if (Compare-Object $before (Get-ChildItem $data -File | Get-FileHash).Hash) {
                throw "$phase changed the disposable profile or history"
            }
            Write-Output "$phase passed executable, profile and history checks"
        }
    }
    finally {
        $target = Get-Item -LiteralPath $scratch.FullName
        if ($target.Parent.FullName -eq [IO.Path]::GetTempPath().TrimEnd('\') -and $target.Name -eq $scratch.Name) {
            Remove-Item -LiteralPath $target.FullName -Recurse -Force
        }
    }
}

$desktop = Join-Path $testDir 'Flow Desktop.exe'
$uninstaller = Join-Path $testDir 'unins000.exe'
$bodyFailed = $false
try {
    Install-Flow
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
    if ($link.TargetPath -ne $desktop -or $link.Arguments -ne '--home') {
        throw "The Flow Start menu shortcut is missing or incorrect"
    }
    $launch = Start-Process -FilePath $desktop -ArgumentList '--help' -Wait -PassThru -WindowStyle Hidden
    if ($launch.ExitCode -ne 0) { throw "The desktop executable did not start" }

    # Simulate metadata and a retained optional runtime from an earlier version.
    $oldMetadata = "$testDir/_internal/flow-0.0.0.dist-info"
    New-Item -ItemType Directory $oldMetadata, "$testDir/cuda" | Out-Null
    Set-Content "$testDir/cuda/preserve-on-upgrade" 'CUDA installation marker'
    Install-Flow
    if ((Test-Path $oldMetadata) -or !(Test-Path "$testDir/cuda/preserve-on-upgrade")) {
        throw "Upgrade must replace packaged files and keep the optional CUDA runtime"
    }
    if ($CheckRollback) { Test-FlowRollback }
}
catch {
    $bodyFailed = $true
    throw
}
finally {
    if (Test-Path $uninstaller) {
        $uninstall = Start-Process -FilePath $uninstaller -Wait -PassThru -WindowStyle Hidden `
            -ArgumentList '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART'
        if (!$bodyFailed -and ($uninstall.ExitCode -ne 0 -or (Test-Path $shortcut) -or
            (Test-Path $desktop) -or (Test-Path "$testDir/cuda"))) {
            throw "Uninstall did not remove Flow and its shortcut"
        }
    }
    elseif (!$bodyFailed) {
        throw "Uninstaller missing at $uninstaller"
    }
}

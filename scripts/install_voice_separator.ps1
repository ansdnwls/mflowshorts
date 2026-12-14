# mflowshorts AI 음성 분리 설치 (더빙할 때 원본의 목소리·음악을 빼고 효과음만 남기기)
#
# 두 가지를 설치합니다.
#   1) Demucs (Meta, MIT): 목소리만 빼기
#   2) BandIt+ 효과음 분리 (Music-Source-Separation-Training, MIT; 모델 K. Watcharasupat):
#      소리를 대사/음악/효과음으로 나눠 효과음만 남깁니다. 기본으로 쓰는 방식입니다. 모델 약 150MB.
#
# 실행 (프로젝트 폴더에서):
#   scripts\install_voice_separator.cmd             NVIDIA 그래픽카드용 PyTorch + Demucs 를 따로 된 가상환경에 설치
#   scripts\install_voice_separator.cmd -Cpu        그래픽카드 없이 CPU 로 (느립니다: 30초 영상에 1~3분)
#   scripts\install_voice_separator.cmd -CheckOnly  아무것도 받지 않고 설치 상태만 확인
#
# 쓰는 도구: Demucs (Meta, MIT). 앱의 .venv 는 건드리지 않고 영문 경로의 별도 가상환경에 설치합니다.
# 용량: GPU 버전 약 3GB. 처음 분리할 때 모델(약 80MB)을 한 번 더 받습니다.
[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [switch]$Cpu
)

$ErrorActionPreference = 'Continue'
Set-StrictMode -Version 2.0
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Pointer = Join-Path $ProjectRoot 'data\demucs-path.txt'
function Test-Ascii([string]$Path) { return ($Path -notmatch '[^\x20-\x7E]') }
if ($env:LOCALAPPDATA -and (Test-Ascii $env:LOCALAPPDATA)) { $Target = Join-Path $env:LOCALAPPDATA 'mflowshorts\demucs' }
else { $Target = Join-Path $env:SystemDrive 'mflowshorts-demucs' }
$VenvPython = Join-Path $Target 'venv\Scripts\python.exe'
$SfxPointer = Join-Path $ProjectRoot 'data\sfx-path.json'
$MsstCommit = '3e6b5011d1a1cd827bd755e87604b11e1d659d5c'
$MsstZip = "https://codeload.github.com/ZFTurbo/Music-Source-Separation-Training/zip/$MsstCommit"
$ModelUrl = 'https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v.1.0.3/model_bandit_plus_dnr_sdr_11.47.chpt'
$ConfigUrl = "https://raw.githubusercontent.com/ZFTurbo/Music-Source-Separation-Training/$MsstCommit/configs/config_dnr_bandit_bsrnn_multi_mus64.yaml"

function Write-Step([string]$Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text) { Write-Host "[OK] $Text" -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host "[경고] $Text" -ForegroundColor Yellow }
function Stop-WithError([string]$Text) { Write-Host "[실패] $Text" -ForegroundColor Red; exit 1 }

function Find-Python {
    $probe = "import sys`nprint('%d.%d' % sys.version_info[:2])`nprint(sys.executable)"
    foreach ($candidate in @('py -3', 'python', 'python3')) {
        $parts = $candidate.Split(' ')
        if (-not (Get-Command $parts[0] -ErrorAction SilentlyContinue)) { continue }
        $prefix = @($parts | Select-Object -Skip 1)
        try { $out = @(& $parts[0] @prefix -c $probe 2>$null) } catch { continue }
        if ($LASTEXITCODE -ne 0 -or $out.Count -lt 2) { continue }
        $v = $out[0].Trim().Split('.')
        if ([int]$v[0] -eq 3 -and [int]$v[1] -ge 10) { return $out[1].Trim() }
    }
    return $null
}

function Test-Install {
    if (-not (Test-Path -LiteralPath $VenvPython)) { return $false }
    $out = @(& $VenvPython -c "import torch, demucs.separate; print('cuda=' + str(torch.cuda.is_available())); print('gpu=' + (torch.cuda.get_device_name(0) if torch.cuda.is_available() else '-'))" 2>&1)
    if ($LASTEXITCODE -ne 0) {
        # Show why (missing package, DLL error) instead of hiding it.
        $out | Select-Object -Last 4 | ForEach-Object { Write-Host "  $_" -ForegroundColor DarkGray }
        return $false
    }
    $text = ($out | ForEach-Object { "$_".Trim() }) -join ', '
    if ($text -match 'cuda=True') { Write-Ok "Demucs 준비됨, 그래픽카드 사용: $text" }
    else { Write-Warn "Demucs 준비됨, 하지만 CPU 로 돌아갑니다 (느림): $text" }
    return $true
}

function Get-TorchIndex {
    $version = @(& $VenvPython -c "import torch; print(torch.__version__)" 2>$null) | Select-Object -First 1
    if ("$version" -match '\+(cu\d+|cpu)') { return "https://download.pytorch.org/whl/$($Matches[1])" }
    return 'https://download.pytorch.org/whl/cpu'
}

function Test-Effects {
    if (-not (Test-Path -LiteralPath $SfxPointer)) { return $false }
    $out = @(& $VenvPython -c "import torch, torchaudio, librosa, spafe, soundfile, yaml, numpy" 2>&1)
    if ($LASTEXITCODE -ne 0) { $out | Select-Object -Last 4 | ForEach-Object { Write-Host "  $_" -ForegroundColor DarkGray }; return $false }
    # Load the real config and weights once, so [OK] means the model actually starts.
    $sfx = Get-Content -LiteralPath $SfxPointer -Raw -Encoding UTF8 | ConvertFrom-Json
    $script = Join-Path $ProjectRoot 'scripts\sfx_separate.py'
    $out = @(& $VenvPython $script --msst $sfx.msst --checkpoint $sfx.checkpoint --config $sfx.config --check 2>&1)
    if ($LASTEXITCODE -ne 0) { $out | Select-Object -Last 4 | ForEach-Object { Write-Host "  $_" -ForegroundColor DarkGray }; return $false }
    Write-Ok '효과음 분리 준비됨 (대사/음악/효과음 → 효과음만 남김)'
    return $true
}

function Install-Effects {
    Write-Step '효과음 분리 (BandIt+) 설치'
    $index = Get-TorchIndex
    & $VenvPython -m pip install torchaudio --index-url $index
    if ($LASTEXITCODE -ne 0) { Stop-WithError "torchaudio 설치 실패 ($index). 다시 실행하세요." }
    & $VenvPython -m pip install librosa 'spafe==0.3.2' soundfile pyyaml
    if ($LASTEXITCODE -ne 0) { Stop-WithError '효과음 분리 패키지 설치 실패. 위 오류를 Claude에게 보내 주세요.' }
    $msstRoot = Join-Path $Target 'msst'
    $msst = Join-Path $msstRoot "Music-Source-Separation-Training-$MsstCommit"
    if (-not (Test-Path -LiteralPath (Join-Path $msst 'models\bandit'))) {
        $zip = Join-Path $Target 'msst.zip'
        & curl.exe -L --fail --retry 5 -o $zip $MsstZip
        if ($LASTEXITCODE -ne 0) { Stop-WithError '모델 코드 내려받기 실패. 다시 실행하세요.' }
        New-Item -ItemType Directory -Force -Path $msstRoot | Out-Null
        Expand-Archive -LiteralPath $zip -DestinationPath $msstRoot -Force
        Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
    }
    $model = Join-Path $Target 'model_bandit_plus_dnr_sdr_11.47.chpt'
    $config = Join-Path $Target 'config_dnr_bandit_bsrnn_multi_mus64.yaml'
    & curl.exe -L --fail --retry 5 -C - -o $model $ModelUrl
    if ($LASTEXITCODE -ne 0) { Stop-WithError '효과음 모델 내려받기 실패. 다시 실행하면 이어 받습니다.' }
    & curl.exe -L --fail --retry 5 -o $config $ConfigUrl
    if ($LASTEXITCODE -ne 0) { Stop-WithError '모델 설정 내려받기 실패. 다시 실행하세요.' }
    $json = [ordered]@{ python = $VenvPython; msst = $msst; checkpoint = $model; config = $config } | ConvertTo-Json
    New-Item -ItemType Directory -Force -Path (Split-Path $SfxPointer) | Out-Null
    [IO.File]::WriteAllText($SfxPointer, $json, (New-Object Text.UTF8Encoding $false))
    if (-not (Test-Effects)) { Stop-WithError '효과음 분리를 불러오지 못했습니다. 위 오류를 Claude에게 보내 주세요.' }
}

Write-Host "mflowshorts AI 음성 분리 설치: $ProjectRoot"
Write-Host "설치 위치: $Target"

if (Test-Install) {
    if ($CheckOnly) {
        if (-not (Test-Effects)) { Write-Warn '효과음 분리는 아직 설치되지 않았습니다. 옵션 없이 다시 실행하세요.' }
        exit 0
    }
    New-Item -ItemType Directory -Force -Path (Split-Path $Pointer) | Out-Null
    [IO.File]::WriteAllText($Pointer, $VenvPython, (New-Object Text.UTF8Encoding $false))
    if (-not (Test-Effects)) { Install-Effects }
    Write-Host ''; Write-Host '앱을 다시 켜면 더빙할 때 원본의 효과음만 남습니다.' -ForegroundColor Green
    exit 0
}
if ($CheckOnly) { Write-Warn '아직 설치되지 않았습니다. scripts\install_voice_separator.cmd 를 옵션 없이 실행하세요.'; exit 0 }

Write-Step 'Python'
$Python = Find-Python
if (-not $Python) { Stop-WithError 'Python 3.10 이상을 찾지 못했습니다. 먼저 scripts\install_windows.cmd 를 실행하세요.' }
Write-Ok $Python

$Index = 'https://download.pytorch.org/whl/cpu'
if (-not $Cpu) {
    Write-Step '그래픽카드'
    $line = $null
    if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
        $line = @(& nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>$null) | Select-Object -First 1
    }
    if (-not $line) { Stop-WithError 'nvidia-smi 가 응답하지 않습니다. 그래픽카드 없이 쓰려면 -Cpu 를 붙여 다시 실행하세요.' }
    $parts = "$line".Split(',') | ForEach-Object { $_.Trim() }
    $driver = 0; [void][int]::TryParse($parts[1].Split('.')[0], [ref]$driver)
    if ($driver -ge 570) { $Index = 'https://download.pytorch.org/whl/cu128' }
    elseif ($driver -ge 560) { $Index = 'https://download.pytorch.org/whl/cu126' }
    else { Stop-WithError "드라이버 $($parts[1]) 은 너무 오래됐습니다. NVIDIA 앱이나 nvidia.com 에서 드라이버를 업데이트한 뒤 다시 실행하세요." }
    Write-Ok "$($parts[0]) (드라이버 $($parts[1])) → $Index"
}

Write-Step '가상환경 만들기'
New-Item -ItemType Directory -Force -Path $Target | Out-Null
if (-not (Test-Path -LiteralPath $VenvPython)) {
    & $Python -m venv (Join-Path $Target 'venv')
    if ($LASTEXITCODE -ne 0) { Stop-WithError '가상환경을 만들지 못했습니다.' }
}
& $VenvPython -m pip install --upgrade pip | Out-Null

Write-Step 'PyTorch 내려받기 (수 GB, 몇 분 걸립니다)'
& $VenvPython -m pip install torch --index-url $Index
if ($LASTEXITCODE -ne 0) { Stop-WithError 'PyTorch 설치 실패. 인터넷 연결을 확인하고 다시 실행하세요 (받은 부분은 이어집니다).' }

Write-Step 'Demucs 설치'
# demucs imports numpy but does not list it; torch on Windows does not bring it either.
& $VenvPython -m pip install 'demucs>=4.1' numpy
if ($LASTEXITCODE -ne 0) { Stop-WithError 'Demucs 설치 실패. 위 오류를 Claude에게 보내 주세요.' }

if (-not (Test-Install)) { Stop-WithError 'Demucs 를 불러오지 못했습니다. 위 오류를 Claude에게 보내 주세요.' }
New-Item -ItemType Directory -Force -Path (Split-Path $Pointer) | Out-Null
[IO.File]::WriteAllText($Pointer, $VenvPython, (New-Object Text.UTF8Encoding $false))
Install-Effects
Write-Host ''
Write-Host '설치 끝. 앱을 다시 켜면 더빙할 때 원본의 효과음만 남습니다.' -ForegroundColor Green
exit 0

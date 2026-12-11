# mflowshorts AI 음성 분리 설치 (더빙할 때 목소리만 빼고 배경음은 남기기)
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
    $out = @(& $VenvPython -c "import torch, demucs.separate; print('cuda=' + str(torch.cuda.is_available())); print('gpu=' + (torch.cuda.get_device_name(0) if torch.cuda.is_available() else '-'))" 2>$null)
    if ($LASTEXITCODE -ne 0) { return $false }
    $text = ($out | ForEach-Object { "$_".Trim() }) -join ', '
    if ($text -match 'cuda=True') { Write-Ok "Demucs 준비됨, 그래픽카드 사용: $text" }
    else { Write-Warn "Demucs 준비됨, 하지만 CPU 로 돌아갑니다 (느림): $text" }
    return $true
}

Write-Host "mflowshorts AI 음성 분리 설치: $ProjectRoot"
Write-Host "설치 위치: $Target"

if (Test-Install) {
    if (-not $CheckOnly) {
        New-Item -ItemType Directory -Force -Path (Split-Path $Pointer) | Out-Null
        [IO.File]::WriteAllText($Pointer, $VenvPython, (New-Object Text.UTF8Encoding $false))
    }
    Write-Host ''; Write-Host '앱을 다시 켜면 편집기의 "목소리 빼고 배경음만 남기기"가 AI 분리로 동작합니다.'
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
& $VenvPython -m pip install 'demucs>=4.1'
if ($LASTEXITCODE -ne 0) { Stop-WithError 'Demucs 설치 실패. 위 오류를 Claude에게 보내 주세요.' }

if (-not (Test-Install)) { Stop-WithError 'Demucs 를 불러오지 못했습니다. 위 오류를 Claude에게 보내 주세요.' }
New-Item -ItemType Directory -Force -Path (Split-Path $Pointer) | Out-Null
[IO.File]::WriteAllText($Pointer, $VenvPython, (New-Object Text.UTF8Encoding $false))
Write-Host ''
Write-Host '설치 끝. 앱을 다시 켜면 "목소리 빼고 배경음만 남기기"가 AI 분리로 동작합니다.' -ForegroundColor Green
exit 0

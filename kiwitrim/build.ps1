# KiwiTrim 빌드 스크립트
#
#   .\kiwitrim\build.ps1                       # 기본 slim onefile → dist\KiwiTrim.exe (사전·엔진 미포함, 첫 실행에 내려받기, 약 12MB)
#   .\kiwitrim\build.ps1 -Variant full         # full onefile → dist\KiwiTrim-full.exe (Kiwi 모델·사전 포함 오프라인용, 약 100MB)
#   .\kiwitrim\build.ps1 -Mode onedir          # 폴더형 (빠른 시작, 확인용)
#   .\kiwitrim\build.ps1 -Clean                # 빌드 캐시 삭제 후 새로 빌드
#
# 주의: --collect-all kiwipiepy 를 쓰면 kiwipiepy.transformers_addon 이
#       transformers/torch/onnxruntime 까지 끌어와 exe가 3.6GB가 된다.
#       kiwipiepy 본체는 자동 분석에 맡기고, 모델 데이터만 따로 담는다.

[CmdletBinding()]
param(
    [ValidateSet('onefile', 'onedir')]
    [string]$Mode = 'onefile',
    [Alias('Profile')]
    [ValidateSet('full', 'slim')]
    [string]$Variant = 'slim',
    [switch]$Clean,
    [switch]$NoSplash
)

$ErrorActionPreference = 'Stop'

$scriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$root        = Split-Path -Parent $scriptDir
$entry       = Join-Path $root 'run_kiwitrim.py'
$assets      = Join-Path $scriptDir 'assets'
$icon        = Join-Path $assets 'kiwitrim.ico'
$splash      = Join-Path $assets 'splash.png'
$lexicon     = Join-Path $assets 'urimalsaem_nouns.txt.gz'
$lexiconMeta = Join-Path $assets 'urimalsaem_nouns.json'
$notice      = Join-Path $assets 'NOTICE_urimalsaem.txt'
$distDir     = Join-Path $root 'dist'
$workDir     = Join-Path $root 'build\kiwitrim'
$specDir     = Join-Path $root 'build'
$exeName     = if ($Variant -eq 'full') { 'KiwiTrim-full' } else { 'KiwiTrim' }

foreach ($path in @($entry, $icon, $splash, $notice)) {
    if (-not (Test-Path $path)) {
        throw "필요한 파일이 없습니다: $path (python tools/make_assets.py 를 먼저 실행하세요)"
    }
}
if ($Variant -eq 'full') {
    # full 배포판은 일반어 사전과 메타·출처 고지문이 **반드시** 들어가야 한다.
    foreach ($required in @($lexicon, $lexiconMeta, $notice)) {
        if (-not (Test-Path $required)) {
            throw "full 프로파일에 필요한 자산이 없습니다: $required (python tools/make_lexicon_asset.py <우리말샘 ZIP>)"
        }
    }
}

# _kiwipiepy.pyd 는 abi3 확장이라 python3.dll(stable ABI shim)에 의존한다.
# PyInstaller는 python313.dll만 넣으므로 python3.dll을 직접 넣어준다.
$pythonHome = (& python -c "import sys; print(sys.base_prefix)").Trim()
$python3Dll = Join-Path $pythonHome 'python3.dll'
$havePython3Dll = Test-Path $python3Dll
if (-not $havePython3Dll) {
    Write-Host "경고: python3.dll을 찾지 못했습니다($python3Dll). 외부 kiwipiepy 로딩이 실패할 수 있습니다." -ForegroundColor Yellow
}

$pyiArgs = @(
    '--noconfirm'
    '--name', $exeName
    '--distpath', $distDir
    '--workpath', $workDir
    '--specpath', $specDir
    '--paths', $root
    '--icon', $icon
    '--add-data', "$icon;kiwitrim/assets"
    '--add-data', "$splash;kiwitrim/assets"
    '--add-data', "$notice;kiwitrim/assets"
    '--noconsole'
    # 무거운 선택적 의존성 차단 (kiwipiepy의 transformers 통합이 끌어오는 것들)
    '--exclude-module', 'transformers'
    '--exclude-module', 'torch'
    '--exclude-module', 'onnxruntime'
    '--exclude-module', 'cv2'
    '--exclude-module', 'nltk'
    '--exclude-module', 'sklearn'
    '--exclude-module', 'matplotlib'
    '--exclude-module', 'pandas'
    '--exclude-module', 'scipy'
    '--exclude-module', 'IPython'
    '--exclude-module', 'notebook'
)

if ($havePython3Dll) {
    $pyiArgs += @('--add-binary', "$python3Dll;.")
}

if ($Variant -eq 'slim') {
    # Kiwi 엔진은 첫 실행 시 내려받아 쓰므로 exe에 넣지 않는다
    $pyiArgs += @(
        '--exclude-module', 'kiwipiepy'
        '--exclude-module', 'kiwipiepy_model'
        '--exclude-module', '_kiwipiepy'
        '--exclude-module', 'numpy'
    )
    Write-Host "프로파일: slim (Kiwi 엔진·사전 미포함, 첫 실행 시 내려받기)" -ForegroundColor Yellow
} else {
    $pyiArgs += @('--collect-all', 'kiwipiepy_model')
    $pyiArgs += @(
        '--add-data', "$lexicon;kiwitrim/assets"
        '--add-data', "$lexiconMeta;kiwitrim/assets"
    )
    Write-Host "프로파일: full (Kiwi 엔진·사전 포함, 오프라인용)" -ForegroundColor Cyan
}

if ($Mode -eq 'onefile') {
    $pyiArgs += '--onefile'
} else {
    $pyiArgs += '--onedir'
}
if ($Clean) {
    $pyiArgs += '--clean'
}
if (-not $NoSplash) {
    $pyiArgs += @('--splash', $splash)
}

$pyiArgs += $entry

Write-Host "== KiwiTrim 빌드 ($Variant / $Mode) ==" -ForegroundColor Cyan
Write-Host "pyinstaller $($pyiArgs -join ' ')" -ForegroundColor DarkGray

& pyinstaller @pyiArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller 빌드 실패 (exit $LASTEXITCODE)"
}

# onefile은 dist\<이름>.exe, onedir은 dist\<이름>\<이름>.exe 이다.
$target = if ($Mode -eq 'onedir') {
    Join-Path $distDir (Join-Path $exeName "$exeName.exe")
} else {
    Join-Path $distDir "$exeName.exe"
}
if (-not (Test-Path $target)) {
    throw "빌드 결과물을 찾을 수 없습니다: $target"
}
if ($Variant -eq 'full' -and $Mode -eq 'onedir') {
    # onedir은 자산이 _internal 아래에 들어간다 — 사전이 빠졌으면 배포 전에 실패시킨다.
    $assetRoot = Join-Path $distDir (Join-Path $exeName '_internal\kiwitrim\assets')
    if (-not (Test-Path (Join-Path $assetRoot 'urimalsaem_nouns.txt.gz'))) {
        throw "onedir 결과물에 일반어 사전이 없습니다: $assetRoot"
    }
}
if ($Variant -eq 'slim' -and $Mode -eq 'onedir') {
    $assetRoot = Join-Path $distDir (Join-Path $exeName '_internal\kiwitrim\assets')
    if (Test-Path (Join-Path $assetRoot 'urimalsaem_nouns.txt.gz')) {
        throw "slim 결과물에 일반어 사전이 들어갔습니다(첫 실행 다운로드로 바뀌어야 함): $assetRoot"
    }
}
if ($Mode -eq 'onefile') {
    $hasLexicon = (& python -c "import sys; from PyInstaller.archive.readers import CArchiveReader; r = CArchiveReader(sys.argv[1]); print('1' if any('urimalsaem_nouns.txt.gz' in k for k in r.toc) else '0')" $target).Trim()
    if ($LASTEXITCODE -ne 0) {
        throw "onefile 아카이브 검사 실패: $target"
    }
    if ($Variant -eq 'full' -and $hasLexicon -ne '1') {
        throw "full onefile 결과물에 일반어 사전이 없습니다: $target"
    }
    if ($Variant -eq 'slim' -and $hasLexicon -ne '0') {
        throw "slim onefile 결과물에 일반어 사전이 들어갔습니다: $target"
    }
}
$sizeMb = [math]::Round((Get-Item $target).Length / 1MB, 1)
Write-Host "완료: $target ($sizeMb MB)" -ForegroundColor Green

# KiwiTrim — 한글 TXT 하드랩 정리

80~90자에서 강제로 줄바꿈된 한글 소설 TXT를, **Kiwi 형태소 분석**으로 문맥에 맞게 다시 이어 붙이는
Windows 데스크톱 앱입니다. 기존 `LuxuryTrim`을 대체하며, `kiwi_txt_cleaner.py`(CLI)의 GUI 버전입니다.

```
원본:  …불리는 곳에 남
       자가 다가온 것은 새벽녘이
       었다.

정리:  …불리는 곳에 남자가 다가온 것은 새벽녘이었다.
```

## 왜 Kiwi인가

줄을 이어 붙일 때 **무조건 공백을 넣으면** `남 자가`, `있 었다`, `발견 하는` 처럼 깨집니다.
LuxuryTrim의 결과물에 실제로 그런 손상이 남습니다. Kiwi는 문맥을 보고 판단합니다.

| 접합 | 올바른 결과 | 단순 공백 삽입 |
|---|---|---|
| `남` + `자가` | `남자가` | `남 자가` ❌ |
| `푼텐` + `사막` | `푼텐 사막` | `푼텐 사막` ✅ |
| `주인` + `은` | `주인은` | `주인 은` ❌ |

## 처음 실행

1. `KiwiTrim.exe`를 원하는 폴더에 둡니다(예: `D:\Tools\KiwiTrim\`).
2. 실행하면 "처음 실행 준비" 창이 뜨고, 필요한 항목을 확인한 뒤 [예]를 누릅니다.
   - 일반어 사전(우리말샘 명사, 약 1.6MB) — GitHub 릴리스에서 받아 **exe 옆**에 설치
   - Kiwi 엔진(약 100MB, 처음 한 번) — PyPI에서 받아 **exe 옆 `kiwi_runtime`** 에 설치
3. 끝나면 바로 사용할 수 있습니다. [아니오]를 누르면 `도구 > 일반어 사전 내려받기…` /
   `도구 > Kiwi 엔진 관리…`에서 나중에 받을 수 있습니다.

설치 위치는 **프로그램 폴더 우선**입니다. `Program Files`처럼 쓸 수 없는 곳이면
일반어 사전은 `%APPDATA%\KiwiTrim`, Kiwi 엔진은 `%LOCALAPPDATA%\KiwiTrim\kiwi_runtime`에 자동으로 설치합니다.

## 주요 기능

- **두 가지 문단 규칙**: 서식(들여쓰기) 기반 / 문장부호 기반 / **자동 감지**
- **미리보기**: 저장 전에 원본↔정리본을 좌우로 비교, 이어진 지점을 노란색으로 표시
- **드래그앤드롭**: 탐색기에서 txt 파일·폴더를 창에 끌어다 놓기
- **폴더 일괄 처리**: 하위 폴더 포함(옵션: `settings.json`의 `include_subdirs`), 진행률·남은 작업 표시, 중지 가능
- **인코딩 자동 감지**: UTF-8 / UTF-8 BOM / CP949(EUC-KR), 출력 인코딩 선택
- **데이터 보호**: 기본은 원본 보존(`-cleaned.txt` 생성), 덮어쓰기 시 `.bak` 백업, 백업에서 복원
  - 실행 전에 저장 경로를 검사하고, 저장 직전에 **한 번 더** 확인해 다른 입력이나 이미 있는 파일을 조용히 덮어쓰지 않습니다.
  - 인코딩을 판정하지 못한 파일(깨진 바이트)은 **원본 덮어쓰기를 거부**합니다.
  - 미리보기는 용어집을 바꾸지 않고, 원본이 바뀌었으면(크기·시각·내용 해시) 저장을 거부합니다.
  - 원본 덮어쓰기는 배치·미리보기 모두 **확인 대화상자**를 거칩니다.
- **설정 저장**: 옵션·창 크기를 `%APPDATA%\KiwiTrim\settings.json`에 보관
  (이전 `LuxuryTrim.ini`는 읽기만 해서 이관 — 설치 위치를 옮겼다면 INI를 프로그램 폴더에 복사하거나 `KIWITRIM_LEGACY_INI`로 지정)

## 화면

| 메인 창 | 미리보기 (좌: 원본 / 우: 정리본) |
|---|---|
| ![메인 창](docs/images/01-main.png) | ![미리보기](docs/images/02-preview.png) |

미리보기는 이어진 지점을 노란색으로 표시합니다(스크롤 애니메이션):

![미리보기 스크롤](docs/images/03-preview-scroll.gif)

Kiwi 엔진 관리(전역 설치본을 자동 감지한 상태):

![Kiwi 엔진 관리](docs/images/04-runtime.png)

> 이미지는 `python tools/capture_screens.py`로 언제든 다시 만들 수 있습니다.

## 빠른 시작 (빌드된 exe)

배포본은 두 가지입니다.

| 파일 | 크기 | Kiwi 엔진 | 첫 실행 |
|---|---|---|---|
| `dist\KiwiTrim.exe` | **약 12MB** | 최초 실행 시 확보 | 4초 (설치 시 1회 다운로드) |
| `dist\KiwiTrim-full.exe` | 약 100MB | **포함** | 4.5초 (압축 해제) |

1. exe 실행 (첫 실행은 스플래시 표시)
2. txt 파일을 창에 끌어다 놓기
3. 필요하면 파일을 더블클릭해 **미리보기**
4. **[정리 실행]** → 같은 폴더에 `파일명-cleaned.txt` 생성

## Kiwi 엔진(런타임) 선택

slim exe는 Kiwi를 포함하지 않으므로, 실행할 때 아래 순서로 엔진을 찾습니다.

| 순위 | 위치 | 설명 |
|---|---|---|
| 1 | **번들** | `KiwiTrim-full.exe`(full)에 포함된 모델 |
| 2 | **전용 폴더** | exe 옆 `kiwi_runtime\` (휴대용) |
| 3 | **사용자 폴더** | `%LOCALAPPDATA%\KiwiTrim\kiwi_runtime` |
| 4 | **전역 설치본** | 이미 설치된 kiwipiepy (site-packages 자동 스캔) |
| 5 | **직접 지정** | 설정에서 폴더 선택 |

- 4번 덕분에 **PC에 이미 `pip install kiwipiepy`가 되어 있으면 그대로 동작**합니다.
- 아무것도 없으면 [Kiwi 엔진] 버튼(또는 도구 메뉴)에서 **내려받아 설치**할 수 있습니다.
  PyPI에서 kiwipiepy(abi3 휠)·kiwipiepy_model(sdist)·tqdm·numpy를 받아 지정한 폴더에 풀어 놓습니다(약 100MB, 2~3초).
- 설정(`runtime_source`/`runtime_path`/`kiwi_version`)은 `settings.json`에 저장되고, 이후 언제든 바꿀 수 있습니다.

### ⚠ 한글 경로 제약 (자동 우회)

Kiwi의 C++ 로더는 모델 경로를 ANSI로 열기 때문에 **한글·유니코드 경로에서 모델을 읽지 못합니다**
(`Cannot open extract.mdl`). 그래서 경로에 한글이 있으면 모델을 ASCII 위치
(`C:\Users\Public\KiwiTrim\model`)로 **자동 복사해 사용**하고, 상태 표시줄에 안내를 띄웁니다.
이 사본은 한 번만 만들고 재사용합니다(약 104MB).


## 개발 환경에서 실행

```powershell
pip install kiwipiepy tkinterdnd2      # 실행에 필요
python run_kiwitrim.py                 # 또는 python -m kiwitrim.main
```

## 빌드

```powershell
python tools/make_assets.py                       # 아이콘/스플래시 생성 (Pillow 필요)
.\kiwitrim\build.ps1                              # 기본 slim: dist\KiwiTrim.exe (약 12MB, 첫 실행 다운로드)
.\kiwitrim\build.ps1 -Variant full                # full: dist\KiwiTrim-full.exe (엔진·사전 포함, 약 100MB)
.\kiwitrim\build.ps1 -Mode onedir                 # 폴더형: 시작이 더 빠름
.\kiwitrim\build.ps1 -Clean                       # 캐시 삭제 후 새로 빌드
```

> **주의 1**: `--collect-all kiwipiepy` 를 쓰면 `kiwipiepy.transformers_addon`이
> `transformers` → `torch`/`onnxruntime`/`cv2`까지 끌어와 **exe가 3.6GB, 첫 실행 53초**가 됩니다.
> `build.ps1`은 필요한 것만 담고 무거운 모듈은 제외합니다.
>
> **주의 2**: `_kiwipiepy.pyd`는 stable ABI(abi3) 확장이라 **`python3.dll`** 에 의존합니다.
> PyInstaller는 `python313.dll`만 넣으므로 `build.ps1`이 `python3.dll`을 직접 추가합니다.
> 이게 빠지면 `DLL load failed while importing _kiwipiepy` 로 실패합니다.

## 정리 규칙

### 서식 기반 (LAYOUT)

| 원본 줄 | 처리 |
|---|---|
| 빈 줄 | 문단 경계 |
| 앞 0~1칸 | 앞 문단의 이어지는 줄 (하드랩) |
| 앞 2칸 | 새 문단 시작 |
| 앞 4칸 이상, `///` | 제목·시·구분자로 보고 그대로 보존 |

### 문장부호 기반 (PUNCT)

다른 사이트에서 받은 파일용. 아래를 모두 만족하면 다음 줄과 잇습니다.

- 다음 줄이 비어 있지 않고, 들여쓰기가 2칸 미만
- 현재 줄이 `. ! ? ” ’ ) …` 등으로 끝나지 않음
- 다음 줄이 `"`, `-`, `*`, `1.`, `///` 같은 새 블록 표시로 시작하지 않음

### 자동 감지

들여쓰기 2칸 비율 ≥15% **그리고** 1칸 비율 ≥10% → 서식 기반, 그 외 → 문장부호 기반.
결정 이유는 미리보기 창 상단에 표시됩니다.

## 주요 옵션

| 옵션 | 기본값 | 설명 |
|---|---|---|
| 문단 규칙 | 자동 감지 | 서식/문장부호/자동 |
| 줄 잇기 판정 | Kiwi | Kiwi 판정 / 항상 띄우기 / 항상 붙이기 |
| 시리즈 표기 학습 | 꺼짐 | 같은 폴더 텍스트의 붙여쓰기 관례를 학습해 Kiwi의 잘못된 띄우기를 보정 |
| 시리즈 범위 | 이 폴더만 | `이 파일만` / `이 폴더만` / `이 폴더 + 하위 폴더` 중 선택 |
| 일반어 사전 | 자동 탐색 | slim은 첫 실행 시 GitHub 릴리스에서 내려받고, full·개발 실행은 포함된 사전 사용 |
| 제목·시 줄 보존 | 켜짐 | 들여쓴 짧은 줄을 건드리지 않음 |
| 이중 공백 정리 | 켜짐 | 옛 자간 맞추기 흔적 제거 |
| 마침표 뒤 공백 보정 | 켜짐 | `끝.그리고` → `끝. 그리고` |
| 문단 사이 빈 줄 | 1 | 0~3 |
| 출력 인코딩 | 원본과 동일 | UTF-8 / UTF-8 BOM / CP949 |
| 저장 위치 | 같은 폴더 | 지정 폴더 / 원본 덮어쓰기 |
| 파일명 접미사 | `-cleaned` | |

### 시리즈 표기 학습 (`learn_style`, 기본 꺼짐)

Kiwi 사전에 없는 고유어(무협 용어·인명·지명)는 하드랩 접합점에서
`일주 천 시키는`, `마 공들이`처럼 잘못 띄워집니다. 이 옵션을 켜면
**같은 폴더에 있는 원본 txt**(= 한 시리즈)를 코퍼스로 삼아 그 책의 표기를 따릅니다.

- Kiwi가 **띄운** 접합점만 다시 판단하며, Kiwi가 붙인 것은 건드리지 않습니다.
- 코퍼스 어휘는 **접두(prefix) 형태**로 셉니다. 한국어는 조사가 붙어 표면형이 달라지므로
  정확 일치로만 세면 `암흑마교가`·`마공을` 같은 표기를 놓칩니다(실측: `암흑마교` 원문 26회 → 정확 일치 0회).
  줄 끝·줄 머리 조각(`일주`·`천`)은 단어-끝 등장만 따로 세어 걸러 냅니다.
- 두 조각이 각각 독립 단어로 자주 쓰이면(`한` + `명도`) 붙이지 않고,
  조사·어미·용언 경계도 붙이지 않습니다(오탐 방지). 단, 용어집·사전에 등재된 합성어
  (`암흑마교`)는 이 판단을 이깁니다.
- 줄이 이어진 **정리본(`*-cleaned.txt`)이 있으면 그것을 우선** 사용합니다(단어 경계가 정확합니다).
- 실측(묵향 1권, 4,687 접합점): 띄움 판정 2,090개 중 **100개 보정**, 처리 시간 3.0s → 6.7s(코퍼스 인덱스 0.6s 포함).
  보정 내용은 대부분 실제 단어 복원(`일주천`, `마공들`, `무영문`, `청월검법`, `협정서`, `대설산`, `암흑마교`)입니다.

한 시리즈를 한 폴더에 모아 두고 그 폴더 전체를 정리할 때 가장 효과가 큽니다.

#### 일반어 사전 (우리말샘 명사 목록)

일반어/고유어 구분에 쓰는 우리말샘 명사 목록(`urimalsaem_nouns.txt.gz`, 약 44만 개·1.6MB)입니다.

- 기본 slim 배포판(`KiwiTrim.exe`)은 첫 실행(또는 `도구 > 일반어 사전 내려받기…`) 시 GitHub 릴리스에서 내려받아
  프로그램 폴더(쓰기 불가 시 `%APPDATA%\KiwiTrim`)에 설치합니다.
- 오프라인 full 배포판(`KiwiTrim-full.exe`)과 개발 환경에서는 `kiwitrim/assets/urimalsaem_nouns.txt.gz`가
  기본으로 포함되어 있어 별도 다운로드 없이 바로 동작합니다.
- 탐색 우선순위: 사용자 지정(`lexicon_path`) → `%APPDATA%\KiwiTrim\urimalsaem_nouns.txt`(ZIP 변환본) →
  설치된 사전(프로그램/사용자 폴더) → 포함된 사전.
- 목록은 **접합 판정의 근거로만** 쓰고, Kiwi 전역 사전은 건드리지 않습니다.
  (전역 주입은 다른 접합점 판정을 흔드는 것을 실측으로 확인했습니다.)
- 적용 조건은 **“이 책에 한 번 등장 + 사전에 명사로 등재”** 입니다. 코퍼스 2회 근거와 동등하게 봅니다.
- **일반어는 사전, 고유어는 용어집**으로 나뉩니다. 사전 등재어(`협정서`, `기와집`, `대설산`)는
  용어집에서 자동 제외되고, 미등재 고유어(`암흑마교`, `천마신교`)만 용어집에 쌓입니다.
- 실측(묵향 1권): 보정 100곳, 용어집 1,545개(고유어만).
- 사전을 바꾸고 싶으면 고급 탭에서 `전체 내려받기` ZIP을 고르고 **[ZIP에서 만들기]** 를 누르면
  `%APPDATA%\KiwiTrim\urimalsaem_nouns.txt`로 새로 만듭니다.
- 출처: 국립국어원 우리말샘(CC BY-SA 2.0 KR). 자세한 내용은 `kiwitrim/assets/NOTICE_urimalsaem.txt`.

#### 용어집 누적 (`<프로그램 폴더>\glossary\<시리즈>.txt`)

용어집은 **Kiwi 사전이 아니라 판정 근거**이며, **시리즈별 파일**로 나뉩니다.

| 항목 | 내용 |
|---|---|
| 저장 위치 | `<프로그램 폴더>\glossary\<시리즈키>.txt` (exe면 exe 옆, 개발이면 프로젝트 루트) |
| 시리즈 키 | `이 파일만` → 파일명, `이 폴더만`/`하위 포함` → 폴더명, **뒤에 범위·위치 해시 8자** |
| 공용 계층 | **없음** — 일반어는 포함된 사전이 담당하고, 고유어는 본질적으로 시리즈 종속입니다 |
| 이전 파일 | `<프로그램 폴더>\glossary.txt`는 **읽기 전용 공통 근거**로만 함께 읽습니다(삭제 가능) |
| 쓰기 실패 | 프로그램 폴더에 쓸 수 없으면 `%APPDATA%`로 **옮기지 않고** 오류로 알립니다 |
| 예전 이름 파일 | 자동으로 읽지 않습니다. `도구 > 이전 시리즈 용어집 가져오기…`로 현재 시리즈에 합칩니다(원본 유지) |

`책이름-작가이름`처럼 이름이 붙어 있어도 그대로 키로 씁니다(파일시스템에 못 쓰는 문자만 `_`로 치환).
같은 폴더에 서로 다른 소설이 섞여 있으면 범위를 **`이 파일만`**으로 두면 소설별로 분리됩니다.
키 뒤의 해시(예: `묵향 1~27 텍본-3f9c1a2b.txt`)는 **범위와 폴더 경로**에서 나옵니다.
이름이 같은 다른 폴더(`A\1권`, `B\1권`)나 범위를 바꿀 때 용어집이 섞이지 않게 하는 장치입니다.

1. **보정으로 확인된 고유어** — 접합점을 붙일 때마다 해당 시리즈 파일에 기록
2. **시리즈 고유어** — 책에서 단어-끝으로 3회 이상 등장하고 Kiwi가 여러 명사로 쪼개는 단어

실측: 폴더 범위 → `묵향 1~27 텍본-<해시8자>.txt` 1,545개 / 파일 범위 → `묵향 01권-<해시8자>.txt` 188개, `묵향 05권-<해시8자>.txt` 110개로 **분리 저장**됩니다.

- 형식은 `단어<TAB>품사` 텍스트입니다. 직접 편집해도 됩니다(`#` 줄은 무시).
- 초기화하려면 `<프로그램 폴더>\glossary` 폴더를 지우세요(다음 실행에서 다시 쌓입니다).
- 적용 범위는 `learn_style`을 켠 경우입니다(꺼면 읽지도 쓰지도 않음).

## 파일 구조
```
KiwiTrim/
├─ run_kiwitrim.py            # 실행 엔트리
├─ kiwitrim/
│  ├─ main.py                 # DPI/앱 ID 설정 + 진입 로직
│  ├─ selftest.py             # --selftest 자체 점검
│  ├─ core/                   # UI에 의존하지 않는 순수 로직
│  │  ├─ encoding.py          #   인코딩·개행 감지/변환
│  │  ├─ segment.py           #   문단 분해 (LAYOUT/PUNCT/AUTO)
│  │  ├─ glue.py              #   Kiwi 줄 잇기 (실패 시 공백 폴백)
│  │  ├─ corpus.py            #   시리즈 표기 학습 (같은 폴더 어휘 통계)
│  │  ├─ download.py          #   진행률·취소·sha256 검증 다운로더
│  │  ├─ glossary.py          #   시리즈별 용어집 (<프로그램 폴더>\glossary, 파일 잠금)
│  │  ├─ lexicon.py           #   일반어 사전(우리말샘 명사 목록) 파싱·로드·설치
│  │  ├─ runtime.py           #   엔진 탐색/설치/ASCII 미러링
│  │  ├─ cleaner.py           #   파이프라인 + 통계 + 저장 경로
│  │  ├─ storage.py           #   원자적 쓰기, .bak 회전, 복원
│  │  └─ settings.py          #   설정 JSON
│  ├─ ui/
│  │  ├─ app.py               #   메인 창 + 이벤트 루프
│  │  ├─ download_dialog.py   #   첫 실행·사전 다운로드 진행률 대화상자
│  │  ├─ runtime_dialog.py    #   Kiwi 엔진 관리 대화상자
│  │  ├─ filelist.py          #   파일 목록 (Treeview, DnD 수신)
│  │  ├─ options.py           #   옵션 패널 (기본/고급)
│  │  ├─ preview.py           #   좌우 비교 미리보기
│  │  ├─ info.py              #   정보/백업 복원 대화상자
│  │  └─ worker.py            #   백그라운드 워커 + 큐
│  ├─ assets/                 # 아이콘, 스플래시, 우리말샘 사전·메타·고지문
│  ├─ build.ps1               # PyInstaller 빌드
│  └─ requirements.txt
├─ tests/
│  ├─ conftest.py             # pytest 경로 설정
│  ├─ test_core.py            # 83개: 인코딩·분해·접합·저장·무결성·골든
│  ├─ test_runtime.py         # 23개: 엔진 탐색·검증·미러링·설치 계획
│  ├─ test_corpus.py          # 17개: 표기 학습·고유어 수집
│  ├─ test_glossary.py        # 29개: 시리즈별 용어집·잠금·격리
│  ├─ test_lexicon.py         # 19개: 일반어 사전 파싱·로드·분류
│  ├─ test_settings.py        #  7개: 설정 저장·이관·복구
│  ├─ test_download.py        #  4개: 다운로더 체크섬·취소·원자적 교체
│  ├─ test_first_run.py       #  8개: 첫 실행 사전·엔진 자동 설치
│  └─ test_ui.py              #  7개: 워커·정보 창·옵션·미리보기·상태 표시·DPI 목록·아이콘
├─ tools/
│  ├─ make_assets.py          # 아이콘/스플래시 생성 (Pillow)
│  ├─ make_lexicon_asset.py   # 우리말샘 ZIP → 명사 사전 자산 생성
│  └─ capture_screens.py      # 문서용 스크린샷·GIF 생성
├─ docs/
│  ├─ ARCHITECTURE.md         # 구조·데이터 흐름·지켜야 할 불변식
│  ├─ DECISIONS.md            # 설계 결정 기록(문제→선택지→결정→근거)
│  ├─ DEVELOPMENT.md          # 개발 절차·옵션 추가 레시피·체크리스트
│  ├─ BACKLOG.md              # 다음 개선 작업 목록 (P1~P3, 공수 추정)
│  └─ images/                 # 스크린샷·GIF (01-main, 02-preview, 03-preview-scroll, 04-runtime)
├─ CHANGELOG.md               # 변경 기록
├─ pyproject.toml             # pyright/ruff/pytest 설정
├─ .gitignore
└─ kiwitrim_PLAN.md           # 설계 근거·실측값·구현 결과
```

## 테스트

```powershell
python -m pytest tests/test_core.py       # 로직·저장 무결성·골든 (83개)
python -m pytest tests/test_runtime.py    # 엔진 탐색·검증·설치·미러링 (23개)
python -m pytest tests/test_corpus.py     # 표기 학습·고유어 수집 (17개)
python -m pytest tests/test_glossary.py   # 용어집 격리·잠금·병합 (29개)
python -m pytest tests/test_lexicon.py    # 일반어 사전 파싱·로드·분류 (19개)
python -m pytest tests/test_settings.py   # 설정 저장·이관·복구 (7개)
python -m pytest tests/test_download.py   # 다운로더 체크섬·취소 (4개)
python -m pytest tests/test_first_run.py  # 첫 실행 사전·엔진 설치 (8개)
python -m pytest tests/test_ui.py         # 워커·정보 창·옵션·미리보기·상태·아이콘 (7개)
python -m pytest tests                    # 전체 한 번에 (197개)
```

가장 중요한 검증은 **골든 테스트**입니다. 서식 기반 모드 + 동일 옵션으로 처리한 결과가
기존 `kiwi_txt_cleaner.py`의 출력과 **바이트 단위로 동일**해야 통과합니다.
(리팩터링으로 품질이 조용히 나빠지는 것을 막는 안전장치)

## 자체 점검

```powershell
python -m kiwitrim.selftest                     # 개발 환경
dist\KiwiTrim.exe --selftest --sample 소설.txt  # 빌드 결과물
```

`kiwitrim_selftest.json` 에 Kiwi 로드 여부, DnD 지원, 샘플 접합 통계, UI 구성 결과가 기록됩니다.

## 문제 해결

| 증상 | 원인 / 해결 |
|---|---|
| 첫 실행이 3~5초 걸림 | onefile 압축 해제. `build.ps1 -Mode onedir`로 폴더형 빌드하면 즉시 시작 |
| exe가 100MB | `-Variant full`(`KiwiTrim-full.exe`)은 Kiwi 모델(cong.mdl 72MB 등)이 포함됨. 기본 slim 빌드(`KiwiTrim.exe`)는 약 12MB |
| `kiwipiepy를 불러오지 못했습니다` | 엔진이 없음. [Kiwi 엔진]에서 설치하거나 `pip install kiwipiepy` |
| `Cannot open extract.mdl` | 모델 경로에 한글 포함. 앱이 자동으로 ASCII 사본을 만들지만, 실패하면 `%LOCALAPPDATA%`에 설치 |
| `DLL load failed while importing _kiwipiepy` | 빌드에 `python3.dll` 누락. `build.ps1`로 다시 빌드 |
| SmartScreen 경고 | 코드 서명이 없어서 발생. "추가 정보 → 실행" |
| 결과에 `남 자가`가 남음 | 줄 잇기 판정을 "항상 띄우기"로 바꾼 경우. "Kiwi 판정"으로 되돌리기 |
| 이어 붙일 곳을 못 찾음 | 문단 규칙을 "서식 기반"으로 직접 지정하거나, 빈 줄 위치를 확인 |
| CP949로 저장 실패 | 원본에 CP949에 없는 글자가 있음. UTF-8로 저장 (경고 후 자동 대체됨) |

## 알려진 한계

- 형태소 분석 속도는 약 26KB/s 수준입니다(53KB → 1.4초). 3MB 소설은 1~2분 걸리며, 진행률과 중지 버튼으로 대응합니다.
- 문장부호 기반 모드는 서식이 완전히 무너진 파일에서 오탐할 수 있습니다. 이럴 때는 미리보기로 확인하세요.
- EPUB/PDF 생성, 맞춤법 교정, AI 문단 재구성은 지원하지 않습니다.

## 문서 안내

| 문서 | 읽을 사람 | 내용 |
|---|---|---|
| 이 README | 사용자 | 설치·사용법·옵션·문제 해결 |
| [`docs/DECISIONS.md`](docs/DECISIONS.md) | 모두 | **왜 이렇게 만들었는지**(문제→선택지→결정→실측), 채택하지 않은 안, 남은 한계 |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | 코드를 고치는 사람 | 모듈 책임, 데이터 흐름, **지켜야 할 불변식 26개** |
| [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) | 코드를 고치는 사람 | 개발 루프, **옵션 추가 레시피**, 빌드·배포 체크리스트, 지뢰 목록 |
| [`docs/BACKLOG.md`](docs/BACKLOG.md) | 다음 작업자 | 우선순위별 개선 후보(P1~P3)와 접근 방법 |
| [`CHANGELOG.md`](CHANGELOG.md) | 모두 | 버전별 변경·수정·검증 결과 |
| [`kiwitrim_PLAN.md`](kiwitrim_PLAN.md) | 모두 | 왜 이렇게 만들었는지(설계 근거)와 실측값 |

### 설정 파일 키 (`%APPDATA%\KiwiTrim\settings.json`)

| 키 | 기본값 | 의미 |
|---|---|---|
| `mode` | `auto` | 문단 규칙 (`auto`/`layout`/`punct`) |
| `glue_mode` | `kiwi` | 접합 판정 (`kiwi`/`space`/`nospace`) |
| `learn_style` | `false` | 같은 폴더 텍스트로 작가 표기를 학습해 접합 판정 보정 |
| `series_scope` | `folder` | 시리즈 범위: `file`(이 파일만) / `folder`(이 폴더만) / `recursive`(폴더+하위) |
| `lexicon_path` | `` | 일반어 사전 파일 경로(비우면 설치된 사전 또는 포함된 사전 자동 탐색) |
| `preserve_titles`, `slash_section` | `true` | 제목·시 줄 / `///` 구분줄 보존 |
| `collapse_spaces`, `trim_lines`, `period_fix` | `true` | 이중 공백 / 좌우 여백 / 마침표 뒤 보정 |
| `paragraph_blank` | `1` | 문단 사이 빈 줄 수(0~3) |
| `out_encoding`, `out_newline` | `same` | 출력 인코딩 / 개행 |
| `output_mode`, `out_dir`, `suffix` | `same_dir`, ``, `-cleaned` | 저장 위치·접미사 |
| `backup` | `true` | 덮어쓸 때 `.bak` 생성 |
| `include_subdirs` | `true` | 폴더 추가·드롭 시 하위 폴더 포함 |
| `runtime_source`, `runtime_path` | `auto`, `` | 엔진 사용 방식·직접 지정 경로 |
| `kiwi_version` | `0.23.1` | 엔진 설치 시 버전(빈 값이면 최신) |
| `highlight_junctions` | `true` | 미리보기 접합점 강조 |
| `window_geometry`, `last_dir` | `` | 창 크기·마지막 폴더 |
| `first_run_done` | `false` | 첫 실행 다운로드 안내 완료 여부 |

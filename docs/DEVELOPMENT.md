# 개발 절차 — KiwiTrim

이어서 개선 작업을 할 때 그대로 따라 하면 되는 절차서입니다.
구조는 [`ARCHITECTURE.md`](ARCHITECTURE.md), 할 일은 [`BACKLOG.md`](BACKLOG.md)를 보세요.

## 1. 최초 준비

```powershell
cd C:\Users\kalkin7\Dev\2_Local\KiwiTrim   # (경로에 공백 없음 — 따옴표 불필요)
pip install -r kiwitrim\requirements.txt # kiwipiepy, tkinterdnd2, pyinstaller, Pillow
python -m kiwitrim.selftest              # 환경 점검 (kiwi_ready=true 확인)
```

## 2. 3가지 확인 루프

| 목적 | 명령 | 기대 결과 |
|---|---|---|
| 로직만 빠르게 | `python -m pytest tests/test_core.py` | **79/79 통과** |
| 엔진·설치 로직 | `python -m pytest tests/test_runtime.py` | **23/23 통과** |
| 표기 학습(코퍼스) | `python -m pytest tests/test_corpus.py` | **17/17 통과** |
| 용어집 누적 | `python -m pytest tests/test_glossary.py` | **29/29 통과** |
| 일반어 사전 | `python -m pytest tests/test_lexicon.py` | **19/19 통과** |
| 설정·이관 | `python -m pytest tests/test_settings.py` | **7/7 통과** |
| 다운로드 | `python -m pytest tests/test_download.py` | **4/4 통과** |
| 첫 실행 | `python -m pytest tests/test_first_run.py` | **8/8 통과** |
| UI·워커 | `python -m pytest tests/test_ui.py` | **6/6 통과** |
| (전체) `python -m pytest tests` | 9파일 | **192개 통과** |
| 전체(창 생성 포함) | `python -m kiwitrim.selftest` | `kiwi_ready: true`, `ui_built: true`, `problems: []` |

`pytest`가 `pyproject.toml`의 `pythonpath` 설정을 사용해 경로를 자동으로 맞춥니다.

### GUI 직접 실행

```powershell
python run_kiwitrim.py          # 또는 python -m kiwitrim.main
```

### 우리말샘 사전 자산 갱신

우리말샘 명사 사전은 저장소의 `kiwitrim/assets/urimalsaem_nouns.txt.gz` 입니다. 우리말샘이 갱신되면 다시 만드세요.

```powershell
python tools\make_lexicon_asset.py "F:\...\전체 내려받기_우리말샘_xml_YYYYMMDD.zip"
# → 명사 44만여 개 → kiwitrim/assets/urimalsaem_nouns.txt.gz (약 1.6MB)
# → kiwitrim/assets/urimalsaem_nouns.json (개수·자산 sha256·원본 ZIP sha256)
```

같은 ZIP이면 **같은 바이트**가 나옵니다(gzip mtime 0, LF, 고정 파일명).
원본 ZIP을 고정하려면 `--expect-sha256 <64자리>`를 붙이세요(다르면 실패).
사전 자산을 갱신했다면 `kiwitrim/core/lexicon.py`의 `DEFAULT_ASSET_SHA256`도 `urimalsaem_nouns.json`의 `sha256`으로 함께 갱신하세요.

`build.ps1`은 `-Variant full`일 때만 사전을 exe에 넣으며(없으면 빌드 실패), 기본 `slim` 빌드에서는 첫 실행 다운로드용으로 제외합니다.
출처·라이선스 표기는 `kiwitrim/assets/NOTICE_urimalsaem.txt`에 함께 커밋합니다.

### 화면 캡처(문서용)

UI를 바꿨으면 README 스크린샷도 갱신해야 합니다.

```powershell
python tools\capture_screens.py             # 4장 재생성 (약 15초, 창이 잠깐 보임)
python tools\capture_screens.py --only gif  # 일부만 (main|preview|gif|runtime)
```

결과는 `docs/images/`에 저장됩니다(01-main.png, 02-preview.png, 03-preview-scroll.gif, 04-runtime.png).

### 릴리스 절차(배포)

```powershell
# 1) 사전 자산을 새로 만들었다면 kiwitrim/core/lexicon.py 의 DEFAULT_ASSET_SHA256 도 갱신
# 2) 저장소 공개(최초 1회)
gh repo create kalkin7/KiwiTrim --public --source . --remote origin --push
# 3) 릴리스 자산 업로드(고정 URL: /releases/latest/download/<파일명>)
gh release create v1.3.3 --title "v1.3.3 — 고해상도(High-DPI) 파일 목록 행 높이·열 너비 보정" --notes-file <노트> `
  kiwitrim\assets\urimalsaem_nouns.txt.gz kiwitrim\assets\urimalsaem_nouns.json kiwitrim\assets\NOTICE_urimalsaem.txt
# 4) slim onefile 빌드(기본) + 자체 점검
pwsh -File kiwitrim\build.ps1
dist\KiwiTrim.exe --selftest
```

- 사전을 갱신할 때는 **자산 파일·`DEFAULT_ASSET_SHA256`·`urimalsaem_nouns.json`** 을 함께 갱신한다.
- 오프라인 배포용 full 빌드는 `-Variant full`.
- 첫 실행 다운로드는 릴리스가 게시된 뒤에만 동작한다(404면 안내문 표시).

## 3. 옵션을 하나 추가하는 절차 (가장 흔한 작업)

`예: "문단 첫 줄 들여쓰기 넣기"` 같은 옵션을 추가한다면 아래 순서를 지키세요.
**한 곳이라도 빠지면 UI에서 바꿔도 동작하지 않거나 설정이 저장되지 않습니다.**

1. **`core/cleaner.py` → `CleanOptions`** 에 필드 추가 (기본값 포함)
2. **`core/cleaner.py`의 해당 단계**에서 그 값을 실제로 사용
   (문단 분해면 `segment_options()`, 후처리면 `clean_text`)
3. **`core/settings.py` → `AppSettings`** 에 같은 이름의 필드 추가
   (`to_clean_options()`에도 매핑 — 빠지면 재실행 후 초기화됩니다)
4. **`ui/options.py`** 에 위젯 + `tk.Variable` 추가
   → `load_from()`, `apply_to()`, `to_clean_options()` **3곳 모두** 갱신
5. **`tests/test_core.py`** 에 동작 테스트 추가 (`test_` 로 시작하는 함수)
6. 골든 테스트가 깨지지 않는지 확인 — 기본값이 기존 동작과 같아야 통과합니다

## 4. 문단 규칙(모드)을 손보는 절차

| 작업 | 수정 위치 | 주의 |
|---|---|---|
| 서식 기반 규칙 변경 | `core/segment.py::_segment_layout` | 기존 샘플 1297→807줄이 기준값 |
| 문장부호 기반 판정 | `can_join`, `_STOP_END`, `_BLOCK_START` | `test_can_join_respects_stop_end_and_indent` |
| 자동 감지 임계값 | `detect_mode` | 실패 시 사용자가 수동 선택 가능 |
| 새 모드 추가 | `Mode` enum + `MODE_CHOICES` + `segment()` 분기 + UI 라디오 | 이름은 `settings.mode`에도 그대로 저장됨 |

## 5. Kiwi 버전을 올리는 절차

1. `core/runtime.py`의 `DEFAULT_VERSION`과 `core/settings.py`의 `AppSettings.kiwi_version` 기본값 수정 (현재 `0.23.1`)
2. 모델 파일 목록이 바뀌지 않았는지 확인: `REQUIRED_MODEL_FILES` (9종)
   - 파일명이 바뀌면 `validate_dir`이 "모델 파일 누락"으로 거부합니다(의도된 안전장치)
3. `python -m kiwitrim.selftest` → `glue_sample`이 `남자가 다가온 것은`인지 확인
4. 골든 테스트 결과가 바뀌면 **버전 업의 영향**이므로 반드시 검토 후 기준값 갱신
5. 두 exe 재빌드 후 `--selftest` 확인

## 6. 빌드 & 배포 확인 체크리스트

```powershell
python tools/make_assets.py
.\kiwitrim\build.ps1 -Clean                  # dist\KiwiTrim.exe (기본 slim)
.\kiwitrim\build.ps1 -Variant full -Clean     # dist\KiwiTrim-full.exe (오프라인 full)
```

배포 전 반드시:

```powershell
# 1) 창이 실제로 뜨는지 (스모크)
Start-Process .\dist\KiwiTrim.exe; Start-Sleep 8; Get-Process KiwiTrim* | Select Id,MainWindowTitle
# 2) 창 없이 전체 점검
.\dist\KiwiTrim.exe      --selftest --sample .\00_구출대_변환전.txt
.\dist\KiwiTrim-full.exe --selftest --sample .\00_구출대_변환전.txt
```

`dist\kiwitrim_selftest.json`에서 확인할 값:

| 필드 | 정상값 |
|---|---|
| `runtime_source` | full=`bundled`, slim=`portable`/`system`/`user` |
| `kiwi_ready` | `true` |
| `model_dir` | 실제 모델 경로 (한글 경로면 `C:\Users\Public\...`) |
| `sample.junctions` | `550` (샘플 기준) |
| `sample.out_lines` | `807` |
| `sample.남자가` / `남_자가_없음` | 둘 다 `true` |
| `ui_built`, `dnd_available` | 둘 다 `true` |

## 7. 자주 밟는 지뢰

| 지뢰 | 증상 | 대응 |
|---|---|---|
| 모델 검사 없이 `Kiwi()` 호출 | 창이 그냥 사라짐(0xC0000374) | I1 — 반드시 `warmup()` 경유 |
| `--collect-all kiwipiepy` | exe 3.6GB, 첫 실행 53초 | I8 — `build.ps1` 사용 |
| `python3.dll` 누락 | `DLL load failed while importing _kiwipiepy` | I9 — `build.ps1` 사용 |
| 한글 경로에 모델 | `Cannot open extract.mdl` | I3 — `prepare_model_dir` 경유 |
| 워커에서 위젯 직접 조작 | 간헐적 멈춤/크래시 | I6 — 이벤트 큐만 사용 |
| 설정 필드 3곳 누락 | 재시작하면 옵션 초기화 | 3장의 3~4단계 |
| `core`에서 tkinter import | 테스트 불가 | I5 |

## 8. 코딩 규칙

- Python 3.11+ 문법, `from __future__ import annotations` 사용
- 타입 힌트 필수, 공개 함수는 한국어 docstring 1줄
- 파일 IO·네트워크는 **반드시** `try/except`로 감싸고 사용자 메시지로 변환
- `except: pass` 대신 `contextlib.suppress`
- 주석은 "왜"만 적고 "무엇"은 코드로 드러내기
- 정적 검사: `pyproject.toml`(pyright `executionEnvironments`, ruff `src`) 기준
- 커밋 전 `python -m pytest tests`

## 9. 되돌리기 / 복구

- 사용자 데이터: `<파일>.bak` 목록에서 앱의 [백업에서 복원]으로 되돌림
- 설정 초기화: `%APPDATA%\KiwiTrim\settings.json` 삭제
- 엔진 재설치: [Kiwi 엔진] → [내려받아 설치] (기존 폴더는 `.old`로 옮겼다가 삭제)
- 모델 미러 초기화: `C:\Users\Public\KiwiTrim\model` 삭제 (다음 실행 시 재생성)

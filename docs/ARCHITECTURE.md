# 아키텍처 — KiwiTrim

이 문서는 **코드를 이어서 고칠 사람**을 위한 지도입니다.
설계 의사결정의 배경은 [`kiwitrim_PLAN.md`](../kiwitrim_PLAN.md), 작업 절차는
[`DEVELOPMENT.md`](DEVELOPMENT.md), 다음 할 일은 [`BACKLOG.md`](BACKLOG.md)를 보세요.

## 1. 큰 그림

```text
┌─────────────────────────── UI (tkinter, 메인 스레드) ────────────────────────────┐
│  app.KiwiTrimApp                                                                │
│   ├─ filelist.FileList            파일 목록 / DnD 수신 / 상태 셀               │
│   ├─ options.OptionsPanel         규칙·저장·엔진·사전 옵션 (tk 변수 보관)      │
│   ├─ preview.PreviewWindow        원본 ↔ 정리본 좌우 비교 (+ 접합점 강조)       │
│   ├─ runtime_dialog.RuntimeDialog 엔진 탐색/설치/변경                          │
│   ├─ download_dialog.DownloadDialog 첫 실행·일반어 사전 다운로드 진행률        │
│   └─ info.InfoDialog, BackupDialog                                              │
│            │ WorkerEvent(queue) ↑            ↓ CleanWorker(스레드 1개)          │
└────────────┼─────────────────────────────────┼──────────────────────────────────┘
             │                                 │
┌────────────┴───────────── core (tkinter 금지) ┴──────────────────────────────────┐
│ cleaner.process_file ──► encoding.decode_bytes ──► segment.segment               │
│      │                        │                        │                        │
│      │                        │                        ▼                        │
│      │                        │                 glue.GlueEngine.glue            │
│      │                        │                   └─ corpus / glossary / lexicon│
│      ├── storage.write_bytes_atomic ◄── encoding.encode_text ◄── 후처리          │
│      └── settings.AppSettings                                                    │
│                                                                                  │
│ runtime: 엔진 후보 탐색 / PyPI 설치 / ASCII 미러 / sys.path·DLL 연결             │
│ download: 진행률·취소·sha256 검증을 포함한 원자적 파일 다운로드                  │
└──────────────────────────────────────────────────────────────────────────────────┘
```

**의존 방향은 항상 `ui → core`** 입니다. `core`는 tkinter를 import하지 않으므로
단위 테스트가 가능하고 CLI로도 재사용할 수 있습니다(`tests/`가 `core`만 직접 호출).

## 2. 모듈 책임

| 모듈 | 책임 | 주요 공개 API |
|---|---|---|
| `core/encoding.py` | 인코딩·개행 감지/변환, 용량 표기 | `decode_bytes`, `encode_text`, `resolve_encoding`, `resolve_newline`, `format_bytes`, `DecodedText` |
| `core/segment.py` | 줄 → 문단 분해 (LAYOUT/PUNCT/AUTO) | `segment`, `detect_mode`, `can_join`, `SegmentOptions`, `Segmentation`, `Para` |
| `core/glue.py` | Kiwi 접합 판정, 실패 시 폴백, LRU 캐시 | `GlueEngine`(`warmup`, `glue`, `fork`, `configure_model`, `reset`, `set_corpus`, `set_lexicon`, `load_glossary`, `clear_glossary`), `GlueMode` |
| `core/corpus.py` | 시리즈 표기 학습(범위별 어휘 통계·고유어 수집)으로 접합 판정 보정 | `CorpusIndex`(`adjust`, `count`, `evidence`), `corpus_for_scope`, `corpus_for`, `harvest_terms`, `index_texts`, `sibling_texts`, `token_spans` |
| `core/glossary.py` | 시리즈별 고유어 용어집(`<프로그램 폴더>\glossary\<시리즈>.txt`) | `series_path`, `series_key`, `series_dir`, `sanitize_key`, `merge_glossary`, `prune_glossary`, `import_series_glossary`, `read_glossary`, `legacy_path`, `migrate_legacy` |
| `core/lexicon.py` | 우리말샘 ZIP → 명사 목록, 설치본·포함본 로드·다운로드, 일반어/고유어 분류 근거 | `load_available`, `load_bundled`, `bundled_path`, `ensure_asset`, `installed_asset_path`, `describe_available`, `build_from_zip`, `extract_nouns`, `parse_entry` |
| `core/download.py` | 진행률·취소·sha256 검증 기반 원자적 다운로드 | `download_file`, `DownloadError`, `DownloadCancelled` |
| `core/cleaner.py` | 파이프라인·통계·저장 경로 검사·미리보기 저장 | `clean_text`, `process_file`, `plan_destinations`, `existing_destinations`, `destination_key`, `resolve_out_path`, `save_payload`, `commit_staged`, `GlossaryStaging`, `CleanOptions`, `CleanResult`, `JobResult` |
| `core/storage.py` | 원자적 쓰기, 파일 신원/변경 시각 검증, `.bak` 회전, 복원, 파일 잠금 | `atomic_write_bytes`, `atomic_write_text`, `FileLock`, `file_identity`, `read_bytes_verified`, `sha256_stable`, `make_backup`, `list_backups`, `restore_backup` |
| `core/settings.py` | `%APPDATA%\KiwiTrim\settings.json`, 레거시 INI 이관 | `AppSettings`(`load`/`save`/`to_clean_options`), `read_legacy_ini` |
| `core/runtime.py` | 엔진 확보(탐색·설치)·검증·ASCII 미러 | `resolve`, `diagnose`, `activate`, `install`, `ensure_engine`, `plan_install`, `prepare_model_dir`, `validate_dir` |
| `ui/worker.py` | 백그라운드 처리 + 진행률/취소 | `CleanWorker`, `WorkerEvent` |
| `ui/download_dialog.py` | 첫 실행·사전 다운로드 진행률/취소 모달 | `DownloadDialog` |
| `ui/app.py` | 창 구성, 이벤트 루프, 설정 저장 | `KiwiTrimApp` |
| `selftest.py` | 창 없이 엔진·UI·샘플 처리 검증 | `run` (`--selftest`) |

## 3. 데이터 흐름 (정리 1회)

```text
바이트 ──read_bytes_verified──► decode_bytes ──► 문자열
      ──splitlines───────────► 줄 목록
      ──segment──────────────► 문단 목록 (Para: lines + src_lines + kind)
      [learn_style] _apply_style_corpus:
          lexicon.load_available → engine.set_lexicon
          engine.load_glossary([시리즈, legacy_path])
          corpus_for_scope(범위) → harvest_terms → GlossaryStaging(메모리 스테이징)
      for each Para:
          줄마다 trim·이중공백 정리            (_prepare_line)
          GlueEngine.glue(parts) → 본문 + 접합 플래그
              └─ [learn_style] corpus.adjust(parts, 플래그) + evidence(책 1회+사전·용어집=2회)
          마침표 뒤 공백 보정 → 접합점 열 계산   (_post_process, _junction_columns)
      문단 사이에 빈 줄(paragraph_blank) 삽입
      ──encode_text──────────► 바이트 (인코딩·개행 적용)
      ──write_bytes_atomic───► 파일 (임시파일 → 검증 → 원자적 발행)
      [learn_style] 저장 성공 후 GlossaryStaging.commit() → prune_glossary / merge_glossary
```

**후처리 순서는 골든 테스트의 계약입니다.** 순서를 바꾸면
`tests/test_core.py::test_golden_matches_legacy_script`가 깨집니다(의도된 경고).

`JobResult.highlights`는 `{출력 줄 인덱스: [접합 열, ...]}` 형태로, 미리보기에서
`text.tag_add("junction", f"{line}.{col-1}", f"{line}.{col+1}")`로 강조합니다.

## 4. 지켜야 하는 불변식

코드를 고칠 때 아래를 깨면 사용자 환경에서 조용히 실패합니다. 각 항목은 실측으로 확인된 것입니다.

| # | 불변식 | 이유 / 증상 | 방어 수단 |
|---|---|---|---|
| I1 | `Kiwi()` 호출 **전에** 모델 파일 검사를 한다 | 모델이 없거나 불완전하면 예외가 아니라 **프로세스 크래시**(0xC0000374) | `glue.warmup`의 `REQUIRED_MODEL_FILES` 검사, `test_missing_model_falls_back_without_crashing` |
| I2 | `Kiwi(model_path=...)`로 **경로를 명시**한다 | 기본 탐색은 배포 형태에 따라 실패(`Cannot open extract.mdl`) | `GlueEngine._resolve_model_path` |
| I3 | 모델 경로는 **ASCII**여야 한다 | C++ 로더가 ANSI로 열어 한글 경로에서 실패 | `runtime.prepare_model_dir`의 ASCII 미러, `test_prepare_model_dir_mirrors_non_ascii_path` |
| I4 | 정리 결과는 기존 CLI 출력과 **바이트 동일** | 품질/동작이 조용히 변하는 것을 방지 | 골든 테스트 |
| I5 | `core`는 tkinter를 import하지 않는다 | 테스트 가능성·재사용성 | `tests/test_core.py`가 UI 없이 실행됨 |
| I6 | tkinter 위젯은 **메인 스레드에서만** 만진다 | 크래시/멈춤 | 워커는 `queue`에 `WorkerEvent`만 넣음 |
| I7 | 원본 보존이 기본, 쓰기는 원자적 | 데이터 손실 방지 | `storage.write_bytes_atomic`, 기본 출력 `-cleaned.txt` |
| I8 | `--collect-all kiwipiepy` 금지 | torch/onnxruntime까지 딸려와 **3.6GB / 53초** | `build.ps1`의 `--exclude-module` 목록 |
| I9 | 빌드에 `python3.dll` 포함 | abi3 확장 로드 실패(`DLL load failed`) | `build.ps1`의 `--add-binary` |
| I10 | 목록 행 키는 `FileList.key_for(path)` | 경로 표기 차이로 상태 갱신이 누락되는 것 방지 | `app.results` 키 규칙 |
| I11 | 코퍼스 보정은 Kiwi의 **붙임** 판정을 되돌리지 않는다 | 양방향으로 뒤집으면 오탐이 급증한다(정밀도 60% 수준) | `CorpusIndex.adjust`가 `flag=True`인 접합점만 검사 |
| I12 | 용어집·일반어 사전은 **판정 근거로만** 쓰고 Kiwi 사전에 주입하지 않는다 | 주입하면 역방향 판정이 흔들린다(실측: 9.7만 단어 → 71건 변화·다수 오탐, 붙임→띄움 9건) | `GlueEngine.set_glossary`/`set_lexicon` → `CorpusIndex.evidence` |
| I13 | 코퍼스 인덱스는 **접두 + 단어-끝** 카운트를 함께 유지한다 | 정확 일치만 세면 조사 결합형 고유어를 놓친다(실측: `암흑마교` 원문 26회 → 정확 일치 0회) | `index_texts`의 `words`/`exact`/`final` |
| I14 | **일반어는 사전, 고유어는 용어집** | `협정서` 같은 일반어를 고유어 용어집에 쌓으면 분류가 무너진다 | `harvest_terms(general_words=...)`, `_record_glossary` 필터, `glossary.prune_glossary` |
| I15 | 용어집은 **프로그램 폴더 + 시리즈별 파일** | 한 파일에 모으면 서로 다른 소설의 고유어가 섞여 분류가 무너진다. 공용 계층은 두지 않는다(일반어는 사전 담당) | `glossary.series_path`, `series_key`(이름+범위·폴더 해시), `legacy_path`(읽기 전용) |
| I16 | 시리즈 범위는 `file`·`folder`·`recursive` 3단계로 선택한다 | 하위 폴더로 나뉜 시리즈는 근거가 얇아지고, 섞인 폴더는 오염된다 | `corpus_for_scope(src, scope)`, 캐시 키 `(folder, recursive)`·파일별 캐시 분리 |
| I17 | 저장 경로는 **실행 전에** 정규화해 충돌을 검사한다 | 서로 다른 입력이 같은 경로를 쓰면 한 파일이 조용히 사라진다 | `cleaner.plan_destinations`, `existing_destinations`, UI 확인 대화상자 |
| I18 | **손실 디코드**된 텍스트로 원본을 덮어쓰지 않는다 | U+FFFD 치환본을 저장하면 원본 복구가 불가능하다 | `process_file`의 `decode_lossy and in_place` 거부, `save_payload(lossy=...)` |
| I19 | 용어집 변경은 **텍스트 저장 성공 후**에만 반영한다 | 미리보기·실패한 저장이 학습 결과를 바꾸면 사용자가 신뢰할 수 없다 | `GlossaryStaging`, `_write_and_commit`, `commit_staged` |
| I20 | 용어집 RMW는 **고유 임시 파일 + 파일 잠금** | 두 인스턴스가 동시에 갱신하면 한쪽 단어가 사라진다 | `storage.atomic_write_bytes`(mkstemp), `storage.FileLock` |
| I21 | 쓰기 경계는 **계획과 별개로 한 번 더** 확인한다 | 계획 후에 생긴 파일·미리보기 저장 경로가 사전 검사를 우회한다 | `process_file(approved=, protected=)`, `save_payload(approved=, source_digest=, protected=)`, `replace=False` 원자적 발행 |
| I22 | 미리보기는 학습 상태를 **확정하지 않는다** | 미리보기가 '수집 완료'를 남기면 나중 저장이 그 단어를 영영 못 남긴다. 공유 엔진을 바꾸면 배치 판정도 오염된다 | `_apply_style_corpus(persist=)`, `harvest_later`/`mark_persisted`, `commit_staged`, `write` 가드 |
| I23 | 갱신 경로는 **읽을 수 없는·바뀐 용어집을 덮어쓰지 않는다** | 파싱 실패를 빈 사전으로 보면 사용자 단어가 사라진다 | `glossary._read_for_update`, `_write_checked`(지문+sha256, 교체 직전 재확인), `GlossaryError` |
| I24 | **경로 동일성은 덮어쓰기 권한이 아니다** | 정션 재지정 등으로 저장 경로가 원본과 같아질 수 있다 | `_write_and_commit`(모드·승인키만 인정), `protected` 입력 보호(승인보다 우선) |
| I25 | 승인은 **대화상자 전에 고정한 경로 키**, 발행 직전 재확인 | 확인 중 정션 재지정으로 다른 파일을 덮어쓸 수 있다 | `destination_key`, `save_payload(approved=)`, `atomic_write_bytes(verify=)` |
| I26 | 미리보기는 **fork한 엔진**을 쓴다 | 공유 엔진의 근거·캐시가 바뀌면 다음 배치 판정이 오염된다 | `GlueEngine.fork`, `ui/app._start_preview` |

## 5. 스레딩 / 성능

- 워커 스레드는 **1개**, tkinter는 메인 스레드 전용. 통신은 `queue.Queue[WorkerEvent]`.
- `Kiwi()`는 워커 시작 시 1회 생성(약 0.65초). `GlueEngine`이 재사용하며 `reset()`으로 폐기.
- 처리 속도는 약 **26KB/s**(53KB → 1.4초). 진행률은 문단 25개마다 콜백.
- 문단 단위 LRU 캐시(4096) → 한 실행·배치 안에서 반복되는 문단은 재계산하지 않음(미리보기는 I26 격리를 위해 `fork`한 독립 캐시를 사용).
- 취소는 `threading.Event`로 파일 루프에서 확인(현재 파일을 마치고 중단).

## 6. 저장 레이아웃

| 경로 | 내용 |
|---|---|
| `%APPDATA%\KiwiTrim\settings.json` | 모든 옵션 + 창 크기 + 엔진 설정 |
| `<exe 폴더>\glossary\<시리즈키>.txt` | 시리즈별 고유어 용어집 |
| `<exe 폴더>\urimalsaem_nouns.txt.gz` | 첫 실행에 받은 일반어 사전(쓰기 불가 시 `%APPDATA%\KiwiTrim\`) |
| `%APPDATA%\KiwiTrim\urimalsaem_nouns.txt` | 사용자가 ZIP에서 직접 변환한 일반어 사전 |
| `<원본 폴더>\<이름>-cleaned.txt` | 기본 출력 |
| `<파일>.bak`, `.bak.1` … | 덮어쓰기 모드의 백업(최대 99개 회전) |
| `<파일>.before-restore` | 백업 복원 직전 상태 |
| `%LOCALAPPDATA%\KiwiTrim\kiwi_runtime\` | 사용자 폴더 엔진 설치 |
| `<exe 폴더>\kiwi_runtime\` | 휴대용 엔진 설치 |
| `C:\Users\Public\KiwiTrim\model\` | 한글 경로 우회용 모델 미러(자동 생성) |

## 7. 빌드 산출물 관계

```text
run_kiwitrim.py ─(PyInstaller)─► dist\KiwiTrim.exe       (기본 slim, 약 12MB, 첫 실행 다운로드)
                              └► dist\KiwiTrim-full.exe  (오프라인 full, 약 100MB, 번들 엔진·사전)
공통 포함: kiwitrim/core, ui, 아이콘·스플래시·고지문 + python3.dll
full 추가: kiwipiepy/kiwipiepy_model + urimalsaem_nouns.txt.gz/.json
```

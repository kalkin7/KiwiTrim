# KiwiTrim — 한글 TXT 하드랩 정리 GUI 계획서

작성일: 2026-11-12
대상 폴더: `C:\Users\kalkin7\Dev\2_Local\KiwiTrim\` (초기 작성 위치: `C:\Apps\Edit&View\텍스트정리\`)

> **참고**: 이 문서는 v1.0~v1.1 시점의 초기 계획서 및 구현 기록입니다.
> v1.2 이후의 최신 구조·결정·사용법은 [`README.md`](README.md), [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/DECISIONS.md`](docs/DECISIONS.md)를 보세요.

---

## 1. 목표

`kiwi_txt_cleaner.py`(CLI)를 **LuxuryTrim 스타일의 Windows 데스크톱 GUI**로 승격한다.
핵심 가치는 LuxuryTrim보다 **정확한 줄 잇기**(깨진 띄어쓰기 복원)와 **저장 전 미리보기**다.

### 확정된 방향 (사용자 결정)

| 항목 | 결정 |
|---|---|
| GUI 프레임워크 | **Python + tkinter** (드래그앤드롭 포함) |
| 배포 형태 | **단일 exe** (PyInstaller --onefile) |
| 정리 규칙 | **자동 감지 기본 + 수동 설정 가능** |
| 추가 기능 | 미리보기 창 / 드래그앤드롭 / 폴더·하위폴더 일괄 / 설정 저장 + 되돌리기 (전부 채택) |

### 비목표 (Non-goals)

- EPUB/전자책 생성, PDF 변환
- 맞춤법·띄어쓰기 교정(문법 교정), AI 문단 재구성
- 플러그인/매크로 시스템, 다국어 UI(한국어 단일)

---

## 2. 기술 결정 근거

### 왜 Go가 아니라 Python인가

- 줄 잇기의 품질은 `kiwipiepy`의 형태소 분석(`Kiwi.glue`)이 결정한다. 이 패키지는 **CPython 전용 네이티브 확장**이며 Go/Node 바인딩이 없다.
- Go로 가면 Kiwi를 쓰려고 Python을 서브프로세스로 호출해야 하므로 "언어 전환"의 이점이 사라지고, 오히려 exe에 Python 런타임 + Kiwi 모델을 이중 번들해야 한다.
- 검증된 품질 차이:
  - 현재 스크립트: `남자가`, `있었다`, `발견하는` → **정상**
  - 기존 `00_구출대_변환후.txt`(LuxuryTrim): `남 자가`, `있 었다`, `발견 하는` → **깨짐**
- 결론: **Python 3.13 + tkinter 유지**.

### 왜 tkinter인가 (vs PySide6 / pywebview)

- 표준 라이브러리 → 추가 설치 0, exe 부피 최소
- LuxuryTrim과 같은 클래식 Win32 느낌의 UI가 목표와 일치
- **드래그앤드롭 검증 완료**: `tkinterdnd2 0.6.2` 이미 설치됨, `TkinterDnD.Tk()` 로드 및 `tkdnd::drop_target` 호출 성공, `tkdnd/win-x64` 바이너리 동봉 확인
- PyInstaller 훅 존재 확인: `_pyinstaller_hooks_contrib/hooks/stdhooks/hook-tkinterdnd2.py` → 단일 exe 빌드 가능

### 환경 실측값 (계획의 근거)

| 항목 | 측정값 | 계획에 미치는 영향 |
|---|---|---|
| 샘플 파일 | CP949, 1298줄, 52,991 B, 평균 30자/줄(최대 66자) | 인코딩 자동 감지 필수 |
| 들여쓰기 분포 | lead=1: 550, lead=2: 401, lead≥4: 3 | 모드 A(서식 기반) 규칙이 유효 |
| 빈 줄 런 | 1칸: 307회, 3칸: 12회 | 빈 줄 1개로 정규화 |
| Kiwi import | 0.16초 | — |
| `Kiwi()` 초기화 | 0.65초 | 워커 스레드에서 **1회만** 생성 |
| 53KB 정리 | **1.38초** (약 26KB/s) | 3MB 소설 → 약 2분 → **스레드 + 진행률 + 취소 필수** |
| 처리 결과 | 문단 404, 줄 잇기 550(띄움 228/붙임 322), 1298→807줄 | 골든 테스트 기준값으로 사용 |

---

## 3. 아키텍처

```
KiwiTrim/
├─ kiwitrim/
│  ├─ main.py                 # 진입점 (DnD 지원 Tk 생성 → App 실행)
│  ├─ core/
│  │  ├─ encoding.py          # BOM/UTF-8/CP949 감지, 디코드·인코드
│  │  ├─ segment.py           # 문단 분해: 모드 A / 모드 B / 자동 감지
│  │  ├─ glue.py              # Kiwi 래퍼 (띄움·붙임 판정), 폴백, 캐시
│  │  ├─ cleaner.py           # 파이프라인 + 통계 집계
│  │  └─ storage.py           # 읽기/쓰기, 백업, 되돌리기, 설정 JSON
│  ├─ ui/
│  │  ├─ app.py               # 메인 윈도우 (툴바·목록·상태바)
│  │  ├─ filelist.py          # ttk.Treeview 목록 + DnD 드롭 처리
│  │  ├─ options.py           # 옵션 패널 (기본/고급 탭)
│  │  ├─ preview.py           # 원본↔정리본 좌우 비교 창
│  │  ├─ info.py              # 정보(통계) 다이얼로그
│  │  └─ worker.py            # 워커 스레드, Queue, 진행률, 취소
│  ├─ build.ps1               # PyInstaller 빌드 (onefile / onedir)
│  ├─ app.spec                # 아이콘·버전·collect 설정
│  └─ requirements.txt        # kiwipiepy, tkinterdnd2, pyinstaller
├─ tests/
│  ├─ test_segment.py
│  ├─ test_golden.py          # 기존 스크립트 출력과 바이트 동일성
│  └─ test_encoding.py
└─ (기존) 00_구출대_변환전.txt, kiwi_txt_cleaner.py, LuxuryTrim.exe …
```

**원칙**: `core/`는 tkinter를 import하지 않는다(순수 함수 + 콜백). 이렇게 하면 CLI로도 재사용 가능하고 테스트가 쉽다.

---

## 4. 알고리즘 명세

### 4.1 문단 분해 — 모드 A (서식 기반, 현행과 동일)

| 조건 | 처리 |
|---|---|
| 빈 줄 | 문단 경계(flush) |
| lead 0~1칸 | 앞 문단의 이어지는 줄 (하드랩) |
| lead 2칸 | 새 문단 시작 |
| lead ≥4칸 또는 `///` 시작 | 제목·시·구분자 → 단독 보존 |

### 4.2 문단 분해 — 모드 B (문장부호 기반, 범용)

다른 사이트에서 받은 txt 대응. 아래를 **모두** 만족하면 다음 줄과 잇는다.

1. 다음 줄이 비어 있지 않다
2. 현재 줄이 문장 종결부호로 끝나지 않는다: `. ! ? ” ’ " ' ) ] } 」 』 … ~`
3. 현재 줄이 열린 따옴표로 끝나지 않는다: `“ ‘ " ' ( [ { 「 『`
4. 다음 줄이 새 블록 표시로 시작하지 않는다: `" “ ‘ - * # ※ ◇ ◆`, `숫자.`, `///`
5. (옵션) 다음 줄의 들여쓰기가 0~1칸이다

### 4.3 자동 감지

전처리 통계로 모드를 고르고, **결정 이유를 UI에 표시**한다.

```
lead2_ratio ≥ 0.15 and lead1_ratio ≥ 0.10  → 모드 A (서식 기반)
terminator_ratio < 0.55 and blank_ratio < 0.35 → 모드 B (문장부호 기반)
그 외                                        → 모드 B + 경고 배지
```

### 4.4 띄움/붙임 판정 (양 모드 공통)

- `Kiwi.glue(para, return_space_insertions=True)` 결과를 신뢰
- 폴백: Kiwi 미설치·예외 시 → **항상 공백 1칸**(안전한 기본값) + 경고 표시
- 후처리(순서 고정):
  1. 이중 공백 → 1칸 (` {2,}`)
  2. 마침표/물음표/느낌표 뒤 한글 붙음 보정 → 공백 삽입
  3. 줄 앞뒤 공백 제거(옵션, 기본 ON)
  4. 문단 사이 빈 줄 1개(옵션: 2개)

### 4.5 안전 규칙 (데이터 보호)

- 원본은 **항상 보존**. 기본 동작 = 같은 폴더에 `-cleaned.txt` 생성
- `원본 덮어쓰기` 선택 시에만 `.bak` 생성 후 교체(기존 `.bak`이 있으면 `.bak.1`, `.bak.2` … 로 회전)
- 읽기 실패/디코드 실패 파일은 목록에서 `실패` 표시하고 **건너뛴다**(전체 중단 금지)
- 출력 인코딩: `원본과 동일`(기본) / `UTF-8` / `UTF-8 BOM` / `CP949`
- 줄바꿈: `원본과 동일`(기본) / `CRLF` / `LF`
- 정리 결과가 원본보다 **줄 수가 줄지 않았으면** 경고(규칙 미적용 의심)

---

## 5. UI 설계

```
┌─ KiwiTrim — 한글 TXT 정리 ─────────────────────────────────────┐
│ [파일 열기] [폴더 열기] [목록 비우기]        [정리 실행] [중지] │
├────────────────────────────────────────────────────────────────┤
│ 파일명            인코딩  크기 전   크기 후   줄수 전  줄수 후  모드  상태 │
│ 00_구출대_변환전  CP949   51.7KB   —        1298    —      A    대기 │
│ 다른소설.txt      UTF-8   1.2MB    —        2400    —      자동  대기 │
│ …                                                              │
├────────────────────────────────────────────────────────────────┤
│ 미리보기: 파일을 더블클릭하거나 아래 버튼                       │
│ [미리보기]  [출력 폴더 열기]                                    │
├─ 옵션 ─────────────────────────────────────────────────────────┤
│ 모드: (●자동  ○서식기반  ○문장부호기반)                        │
│ ☑ 원본 백업(.bak)   ☑ 제목·시 줄 보존   ☑ 이중 공백 정리        │
│ ☑ 좌우 여백 삭제    ☑ 문단 사이 빈 줄 1개                      │
│ 출력 인코딩: [원본과 동일 ▾]   저장 위치: [같은 폴더 ▾] [찾아보기]│
│                            [정보] [종료]                        │
├────────────────────────────────────────────────────────────────┤
│ [■■■■■■■□□□] 3/12 처리 중…  남은 시간 약 1분 20초              │
└────────────────────────────────────────────────────────────────┘
```

### 미리보기 창

- `Toplevel` + 좌우 `Text` 위젯 2개, **스크롤 동기화**
- 좌: 원본(읽기 전용), 우: 정리본(읽기 전용, 줄 잇기 지점을 배경색으로 하이라이트)
- 상단 통계: `문단 404 · 띄움 228 · 붙임 322 · 1298→807줄`
- 버튼: `[이 결과로 저장]` `[닫기]`

### 드래그앤드롭

- `tkinterdnd2.TkinterDnD.Tk()` 기반 루트
- 파일 목록 영역에 `DND_FILES` 등록 → 파일/폴더 경로 파싱(`tk.splitlist`)
- 폴더 드롭 시 하위 폴더 포함 여부는 옵션(`하위 폴더 포함`, 기본 ON)

### 설정 저장

- `%APPDATA%\KiwiTrim\settings.json` (UTF-8, 원자적 쓰기: temp → replace)
- 저장 항목: 모드, 모든 체크박스, 인코딩, 출력 폴더, 창 크기·위치, 최근 폴더
- **되돌리기**: `백업에서 복원` 메뉴 → `.bak` 목록에서 선택해 원본 복구(복원 전 현재 파일은 `.before-restore`로 보존)

---

## 6. 동시성 / 성능

- `threading.Thread` 1개 + `queue.Queue`로 UI 갱신 (tkinter는 메인 스레드 전용)
- `Kiwi()`는 워커 스레드 시작 시 **1회** 생성 (0.65초)
- 진행률: 파일 단위 + 문단 200개마다 갱신, 남은 시간은 이동 평균으로 추정
- 취소: `threading.Event` → 문단 루프에서 확인, 이미 처리한 파일은 유지
- 대용량 최적화(2단계에서 적용):
  - 이어붙일 필요가 없는 줄(문단이 1줄)은 `Kiwi.glue` 호출 생략 (이미 적용됨)
  - 접합부 판정 캐시: `(앞 어절, 뒤 어절)` 쌍 → bool (`functools.lru_cache`)
  - 목표: 3MB 파일 2분 → 1분 이내

---

## 7. 빌드 / 배포

```powershell
# kiwitrim/build.ps1
pyinstaller --noconfirm --clean `
  --name KiwiTrim `
  --onefile `
  --noconsole `
  --icon assets/kiwitrim.ico `
  --collect-data kiwipiepy `
  --collect-all tkinterdnd2 `
  --add-data "assets;assets" `
  main.py
```

- 산출물: `dist/KiwiTrim.exe` (예상 90~160MB, Kiwi 모델 포함)
- 첫 실행 압축 해제 2~5초 → 스플래시 또는 "Kiwi 준비 중…" 상태 표시
- `build.ps1 -Mode onedir` 옵션도 제공(빠른 시작이 필요할 때)

### 예상 리스크

| 리스크 | 대응 |
|---|---|
| exe 부피 100MB+ | 수용(모델 필수). onedir 대안 제공 |
| onefile 첫 실행 지연 | 스플래시 + 상태 메시지 |
| 백신/SmartScreen 오탐 | 서명 없음 명시, README에 안내 |
| `kiwipiepy` 데이터 누락 | `--collect-data kiwipiepy` + 빌드 후 스모크 테스트 필수 |
| tkdnd 로드 실패 | DnD 미지원 시에도 `[파일 열기]`로 100% 동작(우아한 성능 저하) |
| 한글 경로·공백 경로 | `pathlib` 사용, 인코딩 `utf-8` 고정, `errors='replace'` |

---

## 8. 검증 계획

1. **골든 테스트**: 모드 A + 동일 옵션으로 `00_구출대_변환전.txt` 처리 → 현행 스크립트 출력과 **바이트 동일** 확인
2. **회귀 샘플**: ① 현재 파일 ② 인위적 하드랩(문장 중간 개행) ③ 대화문 위주 ④ CRLF + UTF-8 BOM ⑤ 소량(1KB) 경계
3. **성능**: 53KB / 1MB / 3MB 처리 시간 측정, 취소 응답 200ms 이내
4. **안전성**: 읽기 전용 파일, 잠긴 파일, 존재하지 않는 경로, 0바이트 파일, CP949 깨진 바이트
5. **exe 스모크**: 실행 → 드래그앤드롭 → 폴더 일괄 → 미리보기 → 저장 → 되돌리기 → 설정 재시작 복원

---

## 9. 마일스톤

| 단계 | 내용 | 산출물 | 예상 |
|---|---|---|---|
| **P0** 스파이크 | Kiwi + tkinterdnd2 **단일 exe 빌드 검증**(크기·시작시간 측정) | `dist/KiwiTrim-spike.exe` | 30분 |
| **P1** core 이식 | `core/` 5개 모듈 + 골든 테스트 통과 | `kiwitrim/core/`, `tests/` | 2~3시간 |
| **P2** UI 뼈대 | 목록·옵션·실행·진행률·취소 | `ui/app.py`, `ui/worker.py` | 2~3시간 |
| **P3** 확장 기능 | 미리보기 창, DnD, 폴더·하위폴더 | `ui/preview.py`, `ui/filelist.py` | 2시간 |
| **P4** 마감 | 설정 저장, 정보 창, 되돌리기 | `ui/info.py`, `core/storage.py` | 1~2시간 |
| **P5** 패키징 | 단일 exe 빌드 + 스모크 테스트 + README | `dist/KiwiTrim.exe` | 1시간 |

P0에서 문제가 나오면(예: kiwipiepy 데이터 누락, tkdnd 미로드) 그 자리에서 설계를 조정하고 진행한다.

---

## 10. 구현 결과 (2026-11-12 완료)

| 항목 | 결과 |
|---|---|
| 앱 이름 | **KiwiTrim** (창 제목 `KiwiTrim — 한글 TXT 정리`) |
| 기본 접미사 | `-cleaned` |
| 미리보기 하이라이트 | 구현 (기본 켜짐, 노란색) |
| 단일 exe | `dist\KiwiTrim.exe` **98.7MB**, 첫 실행 **4.7초** |
| 골든 테스트 | 기존 CLI 출력과 **바이트 동일** (15/15 테스트 통과) |

### P0 스파이크에서 발견한 문제 (해결됨)

`--collect-all kiwipiepy` 가 `kiwipiepy.transformers_addon` 을 통해
`transformers → torch/onnxruntime/cv2/llvmlite` 까지 끌어와
**exe 3.6GB, 첫 실행 53초**가 되었다. 모델 파일은 9개 전부 필수임도 확인
(`multi.dict`/`typo.dict` 하나만 빠져도 Kiwi 초기화 실패).

해결: `kiwipiepy` 본체는 자동 분석에 맡기고 `kiwipiepy_model` 데이터만 수집,
무거운 선택 의존성은 `--exclude-module` 로 차단. `kiwipiepy_model` 없이
`Kiwi()` 를 만들면 실패하므로 모델 데이터 번들은 필수.

### 계획 대비 변경 사항
- 패키지 구조를 `core/`, `ui/` 최상위에서 `kiwitrim.core`, `kiwitrim.ui` 로 변경
  (정적 분석·PyInstaller 양쪽에서 임포트가 명확해짐). 실행 엔트리는 `run_kiwitrim.py`.
- 스플래시 스크린과 아이콘을 Pillow로 생성해 추가 (`tools/make_assets.py`).
  onefile 압축 해제 지연을 가리기 위함.
- `--selftest` 자체 점검 모드를 추가해 빌드 결과물을 창 없이 검증.
- Kiwi 호출에는 문단 단위 LRU 캐시를 적용 (미리보기 → 실행 시 재계산 회피).

---

## 11. 추가 라운드: 엔진을 나중에 설치하는 slim 배포 (2026-11-13)

사용자 요구: “배포는 exe 하나, 부수 라이브러리는 이후에 다운로드. PC 전역에 이미 있으면 그걸 사용.”

### 구현

| 모듈 | 역할 |
|---|---|
| `core/runtime.py` | 엔진 탐색(번들→전용폴더→사용자폴더→전역→직접지정), PyPI 다운로드·검증·설치, ASCII 미러링 |
| `ui/runtime_dialog.py` | 엔진 상태·설치 위치·버전 선택, 진행률, 재설치 |
| `build.ps1 -Variant slim` | 모델·kiwipiepy 제외 빌드 |
| `core/glue.py` | `Kiwi(model_path=...)` 명시 로딩 + 실패 시 안전 폴백 |

### 실측 결과

| 항목 | 값 |
|---|---|
| slim exe | **11.8MB** (full 98.7MB 대비 8.4배 감소) |
| 첫 실행(전역 설치본 사용) | **3.9초**, `runtime_source=system` |
| 전용 폴더 사용 | `runtime_source=portable` |
| 엔진 다운로드+설치 | **2.2초** (kiwipiepy abi3 휠 + model sdist + tqdm + numpy) |
| 전용 폴더 용량 | 158MB |

### 발견한 함정 (모두 수정)

1. **`kiwipiepy_model`은 휠이 아니라 sdist**로만 배포된다 → tar.gz에서 패키지 폴더를 찾아 꺼내는 로직 필요.
2. **kiwipiepy는 abi3 휠**(`cp39-abi3-win_amd64`) → 파일명에 ABI 태그가 없어 태그 기반 검사가 오탐.
3. **`_kiwipiepy.pyd`는 `python3.dll`에 의존**하는데 PyInstaller는 `python313.dll`만 넣는다
   → `DLL load failed while importing _kiwipiepy`. 빌드에 `python3.dll`을 직접 추가.
4. **Kiwi는 비ASCII 경로의 모델을 읽지 못한다** (`Cannot open extract.mdl`)
   → 한글 경로면 `C:\Users\Public\KiwiTrim\model`로 자동 미러링.
5. **기본 모델 탐색은 설치 형태에 따라 실패**한다 → 항상 `Kiwi(model_path=...)`로 명시.
6. 모델이 없거나 불완전하면 **예외가 아니라 프로세스 크래시**(0xC0000374)
   → 모델 파일 9종 사전 검사 + `tqdm`/`numpy` 존재 검사 후에만 `Kiwi()` 호출.


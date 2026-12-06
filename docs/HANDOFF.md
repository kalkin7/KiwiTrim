# 작업 인계 — v1.3.0 "첫 실행 다운로드" (2026-12-06 중단)

> 이 문서는 **다음 세션이 이어서 작업하기 위한 기록**입니다.
> 저장소를 GitHub에 공개하기 전에 이 파일을 지우거나 `.gitignore`에 넣으세요.

---

## 1. 무엇을 하던 중이었나

사용자 요청(원문 요지):

> github에 올리고, 사전파일도 압축해서 github에 올린 다음에, 어떤 PC에서 처음 시작할 때
> (실행파일 폴더에 사전 파일이 없을 때) github에서 사전 파일을 받아 그 폴더에 설치.
> 설치는 단일 파일이 가장 좋음. Kiwi 엔진도 exe에 넣지 말고, 처음 시작 시 그 PC에 없으면
> 내려받아 설치 폴더에 저장.

사용자가 확정한 결정(질문 응답):

| 항목 | 결정 |
|---|---|
| 저장소 | `kalkin7/KiwiTrim` **공개**로 생성 |
| 사전 호스팅 | GitHub **Release 자산** (`/releases/latest/download/`) |
| 첫 실행 UX | **한 번 물어보고** 진행(진행률·취소), 거절은 설정에 기록 |
| 빌드 | **slim onefile 기본** + `-Variant full`(오프라인용) 유지 |

설계 근거는 `docs/DECISIONS.md`의 **D9**에 이미 기록되어 있음(커밋됨).

---

## 2. 현재 상태 (가장 중요)

- **HEAD**: `33182ae` — `wip(dist): 첫 실행 다운로드 구현(테스트 1개·문서 3곳 미완)`
  (코드·CHANGELOG·DECISIONS는 이 커밋에 포함됨. 아래 `유실` 항목만 남음)
- **리모트 없음**: GitHub 게시 안 됨(`git remote` 비어 있음).
- **마지막 확인 시점 작업 트리**(이 인계 문서 작성 직후):

```
 M .gitignore
 M CHANGELOG.md
 M docs/DECISIONS.md
 M kiwitrim/build.ps1
 M kiwitrim/core/lexicon.py
 M kiwitrim/core/runtime.py
 M kiwitrim/core/settings.py
 M kiwitrim/selftest.py
 M kiwitrim/ui/app.py
?? kiwitrim/core/download.py
?? kiwitrim/ui/download_dialog.py
?? tests/test_download.py
```

> 위 12개 파일은 `33182ae` 커밋에 포함되었다. 지금 남은 것은 아래 “아직 없음”뿐이다.

- **검증**: `python -m pytest -q` → **163 passed** (마지막 확인 시점)
- **아직 없음**(유실됨):
  - `tests/test_first_run.py`
  - `README.md`의 "처음 실행" 섹션
  - `docs/ARCHITECTURE.md`의 불변식 I27~I29
  - `docs/DEVELOPMENT.md`의 테스트 수(169) 및 릴리스 절차

---

## 3. 이미 구현된 내용 (코드)

| 파일 | 내용 |
|---|---|
| `kiwitrim/core/download.py` (신규) | `download_file(url, target, *, sha256, progress, cancelled, label, timeout)` — 고유 임시 파일 → sha256 검증 → `os.replace`. 404/네트워크 오류를 한국어 메시지로 바꿈. `DownloadError`/`DownloadCancelled` |
| `kiwitrim/core/lexicon.py` | `GITHUB_REPO`, `DEFAULT_ASSET_URL`, `DEFAULT_ASSET_SHA256`, `asset_url()`/`asset_sha256()`(`KIWITRIM_LEXICON_URL`/`KIWITRIM_LEXICON_SHA256` 재정의), `program_asset_path()`, `user_asset_path()`, `installed_asset_path()`, `install_dir()`, `ensure_asset()` 추가. `load_available`/`describe_available` 조회 순서에 "설치된 사전(프로그램/사용자 폴더)" 추가 |
| `kiwitrim/core/runtime.py` | `from .storage import is_writable_dir`, `ensure_engine(progress, version)` — `resolve()`가 None이면 exe 옆 `kiwi_runtime`(쓰기 불가 시 `user_dir`)에 `install(version=DEFAULT_VERSION)` |
| `kiwitrim/core/settings.py` | `first_run_done: bool = False` |
| `kiwitrim/ui/download_dialog.py` (신규) | `DownloadDialog(master, title, message, task, on_done)` — 백그라운드 스레드 + queue 폴링, 진행률·취소, `task(progress, cancelled) -> (ok, message)` |
| `kiwitrim/ui/app.py` | `_needs_download()`, `_maybe_first_run()`(`after(600)`), `_run_first_download()`, `_after_first_download()`, `_download_lexicon()`, 메뉴 `도구 > 일반어 사전 내려받기…`, `bundled_path as bundled_asset_path` import |
| `kiwitrim/build.ps1` | 기본 `Variant = 'slim'`, 자산을 **파일 단위** `--add-data`(ico/splash/notice), `full`만 lexicon+meta 포함, slim 결과물에 사전이 있으면 빌드 실패 |
| `kiwitrim/selftest.py` | slim에서 사전 없음은 정상(`first_run_download`), full/개발에서만 문제로 처리 |
| `.gitignore` | 루트 다운로드 사전(`/urimalsaem_nouns.txt.gz`, `/urimalsaem_nouns.json`) 무시 |

---

## 4. 재작업 시 참고 수치·환경

- `kiwipiepy_model` sdist: **83.8MB** (0.25.0), `kiwipiepy` 휠 10~15MB → 첫 다운로드 ≈ **95MB**
- `gh` CLI 로그인됨: 계정 `kalkin7` (repo scope 있음)
- 사전 자산 sha256: `1dcf56fc797c1aa89527a4366b860077c1d9ba1264caf8e810c6b452c49278b7`
- 릴리스 고정 URL: `https://github.com/kalkin7/KiwiTrim/releases/latest/download/urimalsaem_nouns.txt.gz`
- 기존 exe 3종(onedir/full/slim)은 **v1.2.1 코드**로 빌드되어 있음 → 게시 전에 slim 재빌드 필요

---

## 5. 남은 작업 — 이 순서로

### 5-1. 유실 파일 복구

1. `tests/test_first_run.py` → **부록 A** 전문 저장
2. `README.md` → **부록 B-1** 삽입
3. `docs/ARCHITECTURE.md` → **부록 B-2** 표 행 추가
4. `docs/DEVELOPMENT.md` → **부록 B-3** 반영(테스트 수 169, 릴리스 절차)

### 5-2. 검증

```powershell
cd C:\Users\kalkin7\Dev\2_Local\KiwiTrim
python -m pytest -q                    # 169 passed 기대
python -m ruff check kiwitrim tools tests   # clean 기대
```

### 5-3. 커밋(남은 부분)

```powershell
git add -A tests
git commit -m "test(dist): 첫 실행 다운로드 회귀 테스트 복구"

git add -A docs README.md CHANGELOG.md
git commit -m "docs: v1.3.0 배포 방식·릴리스 절차 기록"
```

### 5-4. 게시(사용자 승인 완료)

```powershell
gh repo create kalkin7/KiwiTrim --public --source . --remote origin --push

# 릴리스 노트 파일을 만든 뒤
gh release create v1.3.0 --title "v1.3.0 — 첫 실행 다운로드" `
  --notes-file dist\release-notes-v1.3.0.md `
  kiwitrim\assets\urimalsaem_nouns.txt.gz kiwitrim\assets\urimalsaem_nouns.json

# 자산 URL 확인(200/302 기대)
Invoke-WebRequest -UseBasicParsing -Method Head `
  "https://github.com/kalkin7/KiwiTrim/releases/latest/download/urimalsaem_nouns.txt.gz"
```

> 주의: 이 인계 문서(`docs/HANDOFF.md`)는 공개 저장소에 올리지 말 것.

### 5-5. 빌드·검증

```powershell
pwsh -NoProfile -File kiwitrim\build.ps1     # 기본 slim onefile(약 10~15MB)

$exe = (Resolve-Path dist\KiwiTrim-slim.exe).Path
Start-Process -FilePath $exe -ArgumentList '--selftest' -Wait -PassThru
Get-Content (Join-Path (Split-Path $exe) 'kiwitrim_selftest.json') -Encoding UTF8
```

확인할 값:
- `problems` 비어 있음
- `lexicon.bundled_exists: false`, `lexicon.installed`(첫 실행 후 채워짐)
- `first_run_download` 안내문 표시
- `dist\KiwiTrim-slim.exe`에 사전이 포함되지 않았는지(빌드 스크립트가 자동 검사)

### 5-6. (선택) 리뷰

고위험 변경(네트워크 다운로드·네이티브 엔진 설치·공개 배포)이므로
사용자가 원하면 `reviewer`로 재리뷰. 이전 라운드에서 확립된 규칙:
- 리뷰가 `PASS`가 아닌 동안 push 금지
- 첫 줄이 `PASS`일 때만 1회 push

---

## 6. 무슨 문제였나 (다음 세션이 피할 것)

### 증상 1 — 도구 응답 공백

- `pwsh`/`read` 응답이 **빈 값**으로 돌아오는 일이 간헐적으로 발생.
- 같은 세션 안에서도 `Get-Date` 같은 단순 명령만 성공하고, `git status`·파일 읽기·`foreach`+`Select-String` 조합은
  빈 출력이 되는 구간이 있었음(파일 문제가 아니라 도구 출력 채널 문제로 판단).

### 증상 2 — 반복 출력(내 오류)

- 응답이 비었는데도 **같은 상태 요약 문장을 수십 회 반복 출력**하며 진전 없이 시간을 소모.
- 사용자 입장에서 "왜 멈췄냐"는 질문이 반복될 수밖에 없었음.

### 그래서 한 결정

- 상태를 확인할 수 없는 조건에서 커밋·푸시·릴리스·빌드를 진행하지 않음(코드는 파일에만 반영된 채 중단).
- 하위 에이전트(worker)에게 남은 작업 체크리스트를 넘긴 적이 있으나 **결과를 읽지 못했고,
  실제 커밋/푸시는 발생하지 않았음**(HEAD `595ae77`, remote 없음 확인).

### 다음 세션 규칙

1. 도구 응답이 **2회 연속 비면** 1회만 재시도 → 실패 시 즉시 **짧은 상태 보고 + 중단**(반복 출력 금지).
2. 상태 확인은 짧은 단일 명령으로: `git status --porcelain`, `git log -1 --oneline`, `python -m pytest -q`.
3. 긴 `foreach`/다중 파이프 조합은 피하고, 단일 명령을 여러 번 실행.
4. 커밋·푸시 전에는 항상 테스트 통과를 먼저 확인(증거 없는 "완료" 보고 금지).
5. 파일 반영과 커밋을 **같은 턴에** 끝내도록 한다(중간에 끊기면 유실 위험).

---

## 부록 A — `tests/test_first_run.py` 전문

```python
"""첫 실행 준비 — 사전 내려받기(ensure_asset)·엔진 자동 설치(ensure_engine)."""

from __future__ import annotations

import gzip
import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core import lexicon, runtime
from kiwitrim.core.download import DownloadError


def _archive(tmp_path: Path) -> tuple[Path, str]:
    source = tmp_path / "source.txt.gz"
    with gzip.open(source, "wt", encoding="utf-8") as handle:
        handle.write("협정서\n천마신교\n")
    return source, hashlib.sha256(source.read_bytes()).hexdigest()


def _point_lexicon_at(tmp_path: Path, monkeypatch, source: Path, digest: str) -> None:
    program = tmp_path / "program"
    program.mkdir(exist_ok=True)
    monkeypatch.setattr(lexicon, "program_asset_path", lambda: program / lexicon.BUNDLE_NAME)
    monkeypatch.setattr(lexicon, "user_asset_path", lambda: tmp_path / "user" / lexicon.BUNDLE_NAME)
    monkeypatch.setattr(lexicon, "install_dir", lambda: program)
    monkeypatch.setattr(lexicon, "asset_url", lambda: source.as_uri())
    monkeypatch.setattr(lexicon, "asset_sha256", lambda: digest)
    lexicon.clear_cache()


def test_ensure_asset_downloads_into_program_folder(tmp_path: Path, monkeypatch) -> None:
    source, digest = _archive(tmp_path)
    _point_lexicon_at(tmp_path, monkeypatch, source, digest)

    installed = lexicon.ensure_asset()

    assert installed.is_file()
    assert installed == lexicon.program_asset_path()
    words, label = lexicon.load_available()
    assert words == frozenset({"협정서", "천마신교"})
    assert label.startswith("설치된 사전")


def test_ensure_asset_is_noop_when_present(tmp_path: Path, monkeypatch) -> None:
    source, digest = _archive(tmp_path)
    _point_lexicon_at(tmp_path, monkeypatch, source, digest)
    lexicon.ensure_asset()

    monkeypatch.setattr(lexicon, "asset_url", lambda: (tmp_path / "none.bin").as_uri())
    assert lexicon.ensure_asset().is_file()


def test_ensure_asset_rejects_wrong_checksum(tmp_path: Path, monkeypatch) -> None:
    source, _digest = _archive(tmp_path)
    _point_lexicon_at(tmp_path, monkeypatch, source, "0" * 64)

    with pytest.raises(DownloadError):
        lexicon.ensure_asset()

    assert not lexicon.program_asset_path().exists()


def test_ensure_engine_installs_into_program_folder(tmp_path: Path, monkeypatch) -> None:
    portable = tmp_path / "kiwi_runtime"
    monkeypatch.setattr(runtime, "resolve", lambda *_a, **_k: None)
    monkeypatch.setattr(runtime, "is_writable_dir", lambda _path: True)
    monkeypatch.setattr(runtime, "portable_dir", lambda: portable)
    calls: list[Path] = []

    def fake_install(target, *, version=None, source=None, progress=None):  # noqa: ANN001
        calls.append(Path(target))
        return runtime.RuntimeInfo(source=source, path=Path(target), version=version or "")

    monkeypatch.setattr(runtime, "install", fake_install)

    info, error = runtime.ensure_engine()

    assert error == ""
    assert info is not None and info.path == portable
    assert calls == [portable]


def test_ensure_engine_skips_when_runtime_exists(monkeypatch) -> None:
    existing = runtime.RuntimeInfo(source=runtime.RuntimeSource.SYSTEM, path=None)
    monkeypatch.setattr(runtime, "resolve", lambda *_a, **_k: existing)

    def boom(*_args, **_kwargs):  # noqa: ANN001
        raise AssertionError("설치하면 안 됩니다")

    monkeypatch.setattr(runtime, "install", boom)

    info, error = runtime.ensure_engine()

    assert info is existing and error == ""


def test_ensure_engine_reports_failure(monkeypatch) -> None:
    monkeypatch.setattr(runtime, "resolve", lambda *_a, **_k: None)
    monkeypatch.setattr(runtime, "is_writable_dir", lambda _path: True)

    def boom(*_args, **_kwargs):  # noqa: ANN001
        raise runtime.RuntimeError_("휠을 받지 못했습니다")

    monkeypatch.setattr(runtime, "install", boom)

    info, error = runtime.ensure_engine()

    assert info is None
    assert "휠을 받지 못했습니다" in error
```

---

## 부록 B-1 — `README.md` 삽입 (상단 소개와 `## 주요 기능` 사이)

```markdown
## 처음 실행

1. `KiwiTrim.exe`를 원하는 폴더에 둡니다(예: `D:\Tools\KiwiTrim\`).
2. 실행하면 "처음 실행 준비" 창이 뜨고, 필요한 항목을 확인한 뒤 [예]를 누릅니다.
   - 일반어 사전(우리말샘 명사, 약 1.6MB) — GitHub 릴리스에서 받아 **exe 옆**에 설치
   - Kiwi 엔진(약 95MB, 처음 한 번) — PyPI에서 받아 **exe 옆 `kiwi_runtime`** 에 설치
3. 끝나면 바로 사용할 수 있습니다. [아니오]를 누르면 `도구 > 일반어 사전 내려받기…` /
   `도구 > Kiwi 엔진 관리…`에서 나중에 받을 수 있습니다.

설치 위치는 **프로그램 폴더 우선**입니다. `Program Files`처럼 쓸 수 없는 곳이면
`%LOCALAPPDATA%\KiwiTrim`에 자동으로 설치합니다.
```

## 부록 B-2 — `docs/ARCHITECTURE.md` 불변식 표에 추가(I26 행 뒤)

```markdown
| I27 | 다운로드는 **UI 계층에서만** 일어난다 | 정리 중간에 네트워크가 끼면 처리 시간·실패가 예측 불가능해진다 | `ui/download_dialog`, `app._maybe_first_run`, `ensure_asset`/`ensure_engine` |
| I28 | 내려받은 파일은 **체크섬 검증 후 원자적으로** 설치한다 | 끊기거나 변조된 파일이 설치되면 앱이 깨진다 | `download.download_file`(임시 파일 + sha256 + replace) |
| I29 | 엔진은 **버전을 고정**해 설치한다 | 네이티브 `.pyd`를 실행 시점에 받아 로드하므로 재현성·보안이 필요하다 | `runtime.ensure_engine`, `install`의 sha256 |
```

## 부록 B-3 — `docs/DEVELOPMENT.md`

- 테스트 표를 아래 값으로 갱신하고 총계를 **169개**로:

```
test_core 73 / test_runtime 18 / test_corpus 17 / test_glossary 26 /
test_lexicon 18 / test_settings 7 / test_download 4 / test_first_run 6  → 169
```

- 테스트 루프 표 앞에 릴리스 절차 섹션 추가:

```markdown
## 릴리스 절차(배포)

1. 사전 자산을 새로 만들었다면 `kiwitrim/core/lexicon.py`의 `DEFAULT_ASSET_SHA256`도 갱신한다.
2. `gh repo create kalkin7/KiwiTrim --public --source . --remote origin --push`
3. `gh release create v1.3.0 --title v1.3.0 --notes-file <노트> kiwitrim\assets\urimalsaem_nouns.txt.gz kiwitrim\assets\urimalsaem_nouns.json`
4. `pwsh -File kiwitrim\build.ps1` (기본 slim onefile) → `dist\KiwiTrim-slim.exe --selftest`
```

---

## 7. 마지막으로 확인한 사실

- HEAD `33182ae`(코드 WIP 커밋), 리모트 없음, 테스트 163개 통과.
- 남은 파일: `tests/test_first_run.py`(부록 A), README·ARCHITECTURE·DEVELOPMENT(부록 B).
- 이 문서(`docs/HANDOFF.md`)는 **공개 저장소 게시 전에 제거**할 것.

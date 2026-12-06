"""환경/빌드 자체 점검.

  개발: python -m kiwitrim.selftest [--sample 파일.txt]
  배포: KiwiTrim.exe --selftest [--sample 파일.txt]

창을 띄우지 않고 Kiwi 로드, 샘플 정리, UI 구성까지 확인한 뒤
kiwitrim_selftest.json 에 결과를 남긴다.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
import traceback
from pathlib import Path

from .core import lexicon

SAMPLE_NAME = "00_구출대_변환전.txt"


def report_path() -> Path:
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path.cwd()
    return base / "kiwitrim_selftest.json"


def find_sample(explicit: str | None) -> Path | None:
    if explicit:
        candidate = Path(explicit)
        return candidate if candidate.is_file() else None
    roots = [Path.cwd()]
    if getattr(sys, "frozen", False):
        roots.insert(0, Path(sys.executable).parent)
    for root in roots:
        candidate = root / SAMPLE_NAME
        if candidate.is_file():
            return candidate
    return None


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--sample", default=None)
    args, _unknown = parser.parse_known_args(argv if argv is not None else sys.argv[1:])

    started = time.perf_counter()
    report: dict[str, object] = {
        "frozen": bool(getattr(sys, "frozen", False)),
        "python": sys.version.split()[0],
    }

    try:
        from .core.cleaner import CleanOptions
        from .core.cleaner import process_file as run_file
        from .core.glue import GlueEngine
        from .core.runtime import activate, describe_resolution, resolve
        from .ui.app import DND_AVAILABLE, KiwiTrimApp

        report["dnd_available"] = DND_AVAILABLE
        report["imports_ok"] = True

        runtime = resolve()
        if runtime is not None:
            activate(runtime)
        report["runtime_source"] = runtime.source.value if runtime else "없음"
        report["runtime"] = describe_resolution()
        report["runtime_path"] = str(runtime.path) if runtime and runtime.path else ""

        engine = GlueEngine()
        report["kiwi_ready"] = engine.warmup()
        report["kiwi_error"] = engine.warmup_error
        report["model_dir"] = str(engine.model_dir) if engine.model_dir else ""
        report["model_note"] = engine.model_note
        report["glue_sample"] = engine.glue(["남", "자가 다가온 것은"])[0]

        words, source = lexicon.load_available()
        bundled = lexicon.bundled_path()
        # 실제로 배포되는 자산은 사용자 사전과 **별도로** 검증한다(사용자 사전이 가려서는 안 된다).
        bundled_words = lexicon.load_bundled(bundled)
        installed = lexicon.installed_asset_path()
        report["lexicon"] = {
            "source": source,
            "words": len(words),
            "bundled_exists": bundled.is_file(),
            "bundled_words": len(bundled_words),
            "bundled_meta": lexicon.bundled_info(),
            "installed": str(installed) if installed is not None else "",
        }

        # 포함 자산은 제품의 일부다. 없거나 읽을 수 없으면 성공(0)으로 끝내지 않는다.
        # 단, slim 빌드는 사전을 포함하지 않고 첫 실행에 내려받는 것이 정상이다.
        saved = report.setdefault("problems", [])
        problems: list[str] = saved if isinstance(saved, list) else []
        report["problems"] = problems
        full_bundle = lexicon.bundled_meta_path(bundled).is_file()
        if bundled.is_file() and not bundled_words:
            problems.append(f"포함된 일반어 사전을 읽지 못했습니다: {bundled}")
        elif bundled.is_file() and len(bundled_words) < 100_000:
            problems.append(
                f"포함된 일반어 사전이 너무 적습니다({len(bundled_words):,}개): {bundled}"
            )
        elif full_bundle and not bundled.is_file():
            problems.append(f"full 빌드인데 포함된 일반어 사전이 없습니다: {bundled}")
        if not bundled.is_file() and installed is None:
            report["first_run_download"] = "사전·엔진은 첫 실행에 내려받습니다(slim)"
        notice = bundled.parent / "NOTICE_urimalsaem.txt"
        try:
            notice_text = notice.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            notice_text = ""
        if not notice_text.strip():
            problems.append(f"우리말샘 출처 고지문이 없거나 비어 있습니다: {notice}")
        elif "우리말샘" not in notice_text:
            problems.append(f"출처 고지문에 출처(우리말샘)가 적혀 있지 않습니다: {notice}")

        from .core.glossary import default_path as glossary_path
        from .core.glossary import migrate_legacy, program_dir, read_glossary, series_dir

        target = glossary_path()
        with contextlib.suppress(OSError):
            migrate_legacy(target)
        report["glossary"] = {
            "legacy_path": str(target),
            "legacy_words": len(read_glossary(target)),
            "series_dir": str(series_dir()),
            "program_dir": str(program_dir()),
            "in_program_dir": target.parent == program_dir(),
        }

        sample = find_sample(args.sample)
        if sample is None:
            report["sample"] = "건너뜀 (샘플 파일 없음)"
        else:
            result = run_file(sample, CleanOptions(), engine, write=False, keep_text=True)
            text = result.result.text if result.result is not None else ""
            report["sample"] = {
                "path": str(sample),
                "status": result.status,
                "mode_used": result.mode_used,
                "in_lines": result.stats.in_lines if result.stats else 0,
                "out_lines": result.stats.out_lines if result.stats else 0,
                "junctions": result.stats.junctions if result.stats else 0,
                "남자가": "남자가" in text,
                "남_자가_없음": "남 자가" not in text,
            }

        app = KiwiTrimApp()
        app.withdraw()
        app.update_idletasks()
        report["ui_built"] = bool(app.filelist.tree.winfo_exists() and app.options.winfo_exists())
        report["kiwi_status_label"] = app.kiwi_var.get()
        with contextlib.suppress(Exception):
            app.destroy()
    except Exception:  # noqa: BLE001 - 자체 점검이므로 모든 예외를 보고한다
        report["error"] = traceback.format_exc()
    finally:
        with contextlib.suppress(ImportError, AttributeError, RuntimeError):
            import pyi_splash  # type: ignore[import-not-found]

            pyi_splash.close()

    report["elapsed_sec"] = round(time.perf_counter() - started, 2)
    target = report_path()
    with contextlib.suppress(OSError):
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    problems = report.get("problems") or []
    return 0 if "error" not in report and not problems else 1


if __name__ == "__main__":
    raise SystemExit(run())

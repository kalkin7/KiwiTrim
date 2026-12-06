"""런타임 탐색/검증 로직 테스트 (네트워크 없이 수행)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core import runtime


def _make_fake_runtime(
    base: Path, *, model_files: tuple[str, ...] | None = None, abi: str | None = None
) -> Path:
    """검증을 통과하는 가짜 런타임 폴더를 만든다."""
    (base / "kiwipiepy").mkdir(parents=True, exist_ok=True)
    (base / "kiwipiepy" / "__init__.py").write_text("", encoding="utf-8")
    model = base / "kiwipiepy_model"
    model.mkdir(parents=True, exist_ok=True)
    (model / "__init__.py").write_text(
        "def get_model_path():\n    import os\n    return os.path.dirname(os.path.abspath(__file__))\n",
        encoding="utf-8",
    )
    for name in model_files if model_files is not None else runtime.REQUIRED_MODEL_FILES:
        (model / name).write_bytes(b"x")
    extension = base / f"_kiwipiepy{(abi or runtime.python_abi_tag())}-win_amd64.pyd"
    extension.write_bytes(b"x")
    for dependency in runtime.RUNTIME_DEPENDENCIES:
        (base / dependency).mkdir(parents=True, exist_ok=True)
    return base


def test_validate_dir_accepts_complete_runtime() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = _make_fake_runtime(Path(tmp) / "rt")
        assert runtime.validate_dir(path) is None


def test_validate_dir_reports_missing_model_files() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = _make_fake_runtime(Path(tmp) / "rt", model_files=("cong.mdl", "sj.morph"))
        problem = runtime.validate_dir(path)
        assert problem is not None
        assert "모델 파일 누락" in problem


def test_validate_dir_rejects_wrong_abi() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = _make_fake_runtime(Path(tmp) / "rt", abi="cp312")
        problem = runtime.validate_dir(path)
        assert problem is not None
        assert "ABI" in problem


def test_validate_dir_rejects_missing_folder() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        problem = runtime.validate_dir(Path(tmp) / "nope")
        assert problem == "폴더가 없습니다"


def test_abi_and_platform_tags_are_nonempty() -> None:
    assert runtime.python_abi_tag().startswith("cp3")
    assert runtime.platform_tag()


def test_pick_core_wheel_prefers_matching_abi() -> None:
    abi = runtime.python_abi_tag()
    plat = runtime.platform_tag()
    files = [
        {"packagetype": "bdist_wheel", "filename": "kiwipiepy-0.23.1-cp312-cp312-win_amd64.whl"},
        {"packagetype": "bdist_wheel", "filename": f"kiwipiepy-0.23.1-{abi}-{abi}-{plat}.whl"},
        {"packagetype": "sdist", "filename": "kiwipiepy-0.23.1.tar.gz"},
    ]
    picked = runtime._pick_core_wheel(files)
    assert picked is not None
    assert abi in picked["filename"]


def test_pick_pure_wheel_prefers_py3_none_any() -> None:
    files = [
        {
            "packagetype": "bdist_wheel",
            "filename": "kiwipiepy_model-0.23.0-cp313-cp313-win_amd64.whl",
        },
        {"packagetype": "bdist_wheel", "filename": "kiwipiepy_model-0.23.0-py3-none-any.whl"},
    ]
    picked = runtime._pick_pure_wheel(files)
    assert picked is not None
    assert picked["filename"].endswith("-py3-none-any.whl")


def test_parse_requirement_extracts_model_range() -> None:
    meta = {"info": {"requires_dist": ["kiwipiepy_model (>=0.23.0,<0.24.0)", "numpy"]}}
    low, high = runtime._parse_requirement(meta)
    assert low == (0, 23, 0)
    assert high == (0, 24, 0)


def test_resolve_returns_none_when_nothing_available() -> None:
    original_scan = runtime.scan_system_dirs
    original_bundled = runtime._bundled_info
    original_portable = runtime.portable_dir
    original_user = runtime.user_dir
    try:
        runtime.scan_system_dirs = list  # type: ignore[assignment]
        runtime._bundled_info = lambda: None  # type: ignore[assignment]
        runtime.portable_dir = lambda: Path("Z:/definitely/missing")  # type: ignore[assignment]
        runtime.user_dir = lambda: Path("Z:/also/missing")  # type: ignore[assignment]
        assert runtime.resolve("auto") is None
    finally:
        runtime.scan_system_dirs = original_scan  # type: ignore[assignment]
        runtime._bundled_info = original_bundled  # type: ignore[assignment]
        runtime.portable_dir = original_portable  # type: ignore[assignment]
        runtime.user_dir = original_user  # type: ignore[assignment]


def test_resolve_prefers_portable_over_system() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        portable = _make_fake_runtime(Path(tmp) / "portable")
        system = _make_fake_runtime(Path(tmp) / "system")
        original_portable = runtime.portable_dir
        original_scan = runtime.scan_system_dirs
        try:
            runtime.portable_dir = lambda: portable  # type: ignore[assignment]
            runtime.scan_system_dirs = lambda: [system]  # type: ignore[assignment]
            info = runtime.resolve("auto")
            assert info is not None
            assert info.source is runtime.RuntimeSource.PORTABLE
            assert info.path == portable
        finally:
            runtime.portable_dir = original_portable  # type: ignore[assignment]
            runtime.scan_system_dirs = original_scan  # type: ignore[assignment]


def test_resolve_falls_back_to_system_install() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        system = _make_fake_runtime(Path(tmp) / "system")
        original_portable = runtime.portable_dir
        original_user = runtime.user_dir
        original_scan = runtime.scan_system_dirs
        try:
            runtime.portable_dir = lambda: Path(tmp) / "no_portable"  # type: ignore[assignment]
            runtime.user_dir = lambda: Path(tmp) / "no_user"  # type: ignore[assignment]
            runtime.scan_system_dirs = lambda: [system]  # type: ignore[assignment]
            info = runtime.resolve("auto")
            assert info is not None
            assert info.source is runtime.RuntimeSource.SYSTEM
        finally:
            runtime.portable_dir = original_portable  # type: ignore[assignment]
            runtime.user_dir = original_user  # type: ignore[assignment]
            runtime.scan_system_dirs = original_scan  # type: ignore[assignment]


def test_activate_injects_path_and_clears_modules() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = _make_fake_runtime(Path(tmp) / "rt")
        info = runtime.RuntimeInfo(source=runtime.RuntimeSource.CUSTOM, path=path)
        original_path = list(sys.path)
        try:
            runtime.activate(info)
            assert str(path) == sys.path[0]
        finally:
            sys.path[:] = original_path


def test_describe_resolution_without_engine():
    original = runtime.resolve
    try:
        runtime.resolve = lambda *_a, **_k: None  # type: ignore[assignment]
        assert "없음" in runtime.describe_resolution()
    finally:
        runtime.resolve = original  # type: ignore[assignment]


def test_system_scan_finds_this_machine_install() -> None:
    """이 PC에 kiwipiepy가 있으면 SYSTEM 후보로 잡혀야 한다(없으면 건너뜀)."""
    dirs = runtime.scan_system_dirs()
    hits = [p for p in dirs if (p / "kiwipiepy").is_dir()]
    if not hits:
        print("  (건너뜀: 이 PC에 전역 kiwipiepy 없음)")
        return
    valid = [p for p in hits if runtime.validate_dir(p) is None]
    print(f"  전역 후보 {len(hits)}개 / 사용 가능 {len(valid)}개")
    assert hits


def test_prepare_model_dir_keeps_ascii_path() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        model_dir = _make_fake_runtime(Path(tmp) / "rt") / "kiwipiepy_model"
        resolved, note = runtime.prepare_model_dir(model_dir)
        assert resolved == model_dir
        assert note == ""


def test_prepare_model_dir_mirrors_non_ascii_path() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        model_dir = _make_fake_runtime(Path(tmp) / "한글폴더" / "rt") / "kiwipiepy_model"
        assert not str(model_dir).isascii()
        mirror_root = Path(tmp) / "ascii_mirror"
        original = runtime.ascii_roots
        try:
            runtime.ascii_roots = lambda: [mirror_root]  # type: ignore[assignment]
            resolved, note = runtime.prepare_model_dir(model_dir)
            assert resolved == mirror_root
            assert "복사" in note
            assert all((mirror_root / name).is_file() for name in runtime.REQUIRED_MODEL_FILES)
            # 두 번째 호출은 기존 사본을 재사용한다
            again, _note = runtime.prepare_model_dir(model_dir)
            assert again == mirror_root
        finally:
            runtime.ascii_roots = original  # type: ignore[assignment]


def test_prepare_model_dir_without_ascii_root_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        model_dir = _make_fake_runtime(Path(tmp) / "한글" / "rt") / "kiwipiepy_model"
        original = runtime.ascii_roots
        try:
            runtime.ascii_roots = list  # type: ignore[assignment]
            resolved, note = runtime.prepare_model_dir(model_dir)
            assert resolved is None
            assert "한글" in note
        finally:
            runtime.ascii_roots = original  # type: ignore[assignment]


def test_prepare_model_dir_handles_missing_folder() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        resolved, note = runtime.prepare_model_dir(Path(tmp) / "nope")
        assert resolved is None
        assert "없습니다" in note


def test_parse_requirement_accepts_hyphen_name() -> None:
    meta = {"info": {"requires_dist": ["kiwipiepy-model (>=0.23.0,<0.24.0)", "numpy"]}}
    low, high = runtime._parse_requirement(meta)
    assert low == (0, 23, 0)
    assert high == (0, 24, 0)


def test_activate_clears_submodules() -> None:
    import types

    with tempfile.TemporaryDirectory() as tmp:
        path = _make_fake_runtime(Path(tmp) / "rt")
        info = runtime.RuntimeInfo(source=runtime.RuntimeSource.CUSTOM, path=path)
        original_path = list(sys.path)
        sub_mod = "kiwipiepy._dummy_sub"
        sys.modules[sub_mod] = types.ModuleType(sub_mod)
        try:
            runtime.activate(info)
            assert sub_mod not in sys.modules
        finally:
            sys.modules.pop(sub_mod, None)
            sys.path[:] = original_path


def test_install_raises_on_cancel() -> None:
    from kiwitrim.core.download import DownloadCancelled

    with tempfile.TemporaryDirectory() as tmp:
        try:
            runtime.install(Path(tmp) / "rt", cancelled=lambda: True)
        except DownloadCancelled:
            return
        raise AssertionError("DownloadCancelled가 발생하지 않았습니다")


def test_install_restores_backup_on_rename_failure() -> None:
    import hashlib
    import zipfile

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        target = base / "kiwi_runtime"
        target.mkdir()
        (target / "marker.txt").write_text("keep-me", encoding="utf-8")

        wheel = base / "dummy.whl"
        with zipfile.ZipFile(wheel, "w") as zf:
            zf.writestr("kiwipiepy/__init__.py", "")
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()

        orig_plan = runtime.plan_install
        orig_validate = runtime.validate_dir
        orig_rename = Path.rename

        def fake_plan(_version=None):
            return [
                runtime.InstallPlan(
                    "kiwipiepy",
                    "0.23.1",
                    wheel.name,
                    wheel.as_uri(),
                    digest,
                    kind="wheel",
                )
            ]

        def failing_rename(self: Path, dst: Path) -> Path:
            if self.name.endswith(".new") and dst == target:
                raise OSError("rename blocked")
            return orig_rename(self, dst)

        runtime.plan_install = fake_plan  # type: ignore[assignment]
        runtime.validate_dir = lambda _p: None  # type: ignore[assignment]
        Path.rename = failing_rename  # type: ignore[assignment]
        try:
            try:
                runtime.install(target)
            except runtime.RuntimeError_:
                pass
            else:
                raise AssertionError("RuntimeError_가 발생하지 않았습니다")
            assert (target / "marker.txt").read_text(encoding="utf-8") == "keep-me"
        finally:
            runtime.plan_install = orig_plan  # type: ignore[assignment]
            runtime.validate_dir = orig_validate  # type: ignore[assignment]
            Path.rename = orig_rename  # type: ignore[assignment]


def test_install_aborts_before_swap_when_cancelled_during_extract() -> None:
    import hashlib
    import zipfile

    from kiwitrim.core.download import DownloadCancelled

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        target = base / "kiwi_runtime"
        target.mkdir()
        (target / "marker.txt").write_text("keep-me", encoding="utf-8")

        wheel = base / "dummy.whl"
        with zipfile.ZipFile(wheel, "w") as zf:
            zf.writestr("kiwipiepy/__init__.py", "")
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()

        orig_plan = runtime.plan_install
        orig_validate = runtime.validate_dir
        orig_extract = runtime._extract
        cancel_flag = False

        def fake_plan(*_args, **_kwargs):
            return [
                runtime.InstallPlan(
                    "kiwipiepy",
                    "0.23.1",
                    wheel.name,
                    wheel.as_uri(),
                    digest,
                    kind="wheel",
                )
            ]

        def cancel_during_extract(whl: Path, dest: Path) -> None:
            nonlocal cancel_flag
            orig_extract(whl, dest)
            cancel_flag = True

        runtime.plan_install = fake_plan  # type: ignore[assignment]
        runtime.validate_dir = lambda _p: None  # type: ignore[assignment]
        runtime._extract = cancel_during_extract  # type: ignore[assignment]
        try:
            try:
                runtime.install(target, cancelled=lambda: cancel_flag)
            except DownloadCancelled:
                pass
            else:
                raise AssertionError("DownloadCancelled가 발생하지 않았습니다")
            assert (target / "marker.txt").read_text(encoding="utf-8") == "keep-me"
        finally:
            runtime.plan_install = orig_plan  # type: ignore[assignment]
            runtime.validate_dir = orig_validate  # type: ignore[assignment]
            runtime._extract = orig_extract  # type: ignore[assignment]


def run_all() -> int:
    tests = [(name, obj) for name, obj in sorted(globals().items()) if name.startswith("test_")]
    failures = 0
    for name, func in tests:
        try:
            func()
        except AssertionError as exc:
            failures += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:  # noqa: BLE001 - 테스트 러너
            failures += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
        else:
            print(f"ok   {name}")
    print(f"\n{len(tests) - failures}/{len(tests)} 통과")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(run_all())

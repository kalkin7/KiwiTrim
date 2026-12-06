"""Kiwi 런타임 확보: 번들 → 이미 설치된 것 → 다운로드 설치.

얇은(slim) exe는 Kiwi 엔진을 포함하지 않는다. 실행할 때 다음 순서로 찾는다.

  1. BUNDLED  : exe에 포함된 모델 (full 빌드)
  2. PORTABLE : exe 옆 `kiwi_runtime` 폴더
  3. USER     : `%LOCALAPPDATA%\\KiwiTrim\\kiwi_runtime`
  4. SYSTEM   : 이미 전역으로 설치된 kiwipiepy (site-packages 자동 스캔)
  5. CUSTOM   : 사용자가 직접 지정한 폴더

주의: 모델 파일이 불완전하면 `Kiwi()` 는 예외가 아니라 프로세스 크래시
(0xC0000374)를 일으킨다. 그래서 사용 전에 반드시 `validate_dir()` 로 검사한다.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import logging
import os
import platform
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .download import USER_AGENT, DownloadCancelled
from .storage import is_writable_dir

APP_DIR_NAME = "KiwiTrim"
RUNTIME_DIR_NAME = "kiwi_runtime"
DEFAULT_VERSION = "0.23.1"

CORE_PACKAGE = "kiwipiepy"
MODEL_PACKAGE = "kiwipiepy_model"
EXTENSION_MODULE = "_kiwipiepy"

PYPI_JSON = "https://pypi.org/pypi/{package}/json"
DOWNLOAD_TIMEOUT = 60
CHUNK_SIZE = 256 * 1024

_LOGGER = logging.getLogger(__name__)

# Kiwi 모델에 반드시 있어야 하는 파일 (하나만 빠져도 초기화 실패)
RUNTIME_DEPENDENCIES: tuple[str, ...] = ("tqdm", "numpy")
REQUIRED_MODEL_FILES: tuple[str, ...] = (
    "cong.mdl",
    "nounchr.mdl",
    "sj.morph",
    "extract.mdl",
    "default.dict",
    "multi.dict",
    "typo.dict",
    "dialect.dict",
    "combiningRule.txt",
)

ProgressFn = Callable[[str, float], None]


class RuntimeSource(str, Enum):
    """엔진을 어디서 가져왔는지."""

    BUNDLED = "bundled"
    PORTABLE = "portable"
    USER = "user"
    SYSTEM = "system"
    CUSTOM = "custom"


RUNTIME_SOURCE_LABELS: dict[str, str] = {
    RuntimeSource.BUNDLED.value: "exe에 포함됨",
    RuntimeSource.PORTABLE.value: "exe 옆 전용 폴더",
    RuntimeSource.USER.value: "사용자 폴더",
    RuntimeSource.SYSTEM.value: "이미 설치된 전역 패키지",
    RuntimeSource.CUSTOM.value: "직접 지정한 폴더",
}
RUNTIME_SOURCE_CHOICES: tuple[tuple[str, str], ...] = (
    ("auto", "자동 (있는 것을 사용)"),
    (RuntimeSource.PORTABLE.value, "exe 옆 전용 폴더"),
    (RuntimeSource.USER.value, "사용자 폴더"),
    (RuntimeSource.SYSTEM.value, "전역 설치본만 사용"),
    (RuntimeSource.CUSTOM.value, "직접 지정한 폴더"),
)


class RuntimeError_(RuntimeError):
    """런타임 준비 실패."""


@dataclass(frozen=True)
class RuntimeInfo:
    """확보한 런타임 정보."""

    source: RuntimeSource
    path: Path | None = None
    version: str = ""
    detail: str = ""

    @property
    def label(self) -> str:
        return RUNTIME_SOURCE_LABELS.get(self.source.value, self.source.value)

    def describe(self) -> str:
        where = "exe 내부" if self.path is None else str(self.path)
        version = f" v{self.version}" if self.version else ""
        return f"{self.label}{version} — {where}"


# --------------------------------------------------------------------- 경로
def app_dir() -> Path:
    """exe(또는 스크립트)가 있는 폴더."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def portable_dir() -> Path:
    return app_dir() / RUNTIME_DIR_NAME


def user_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / APP_DIR_NAME / RUNTIME_DIR_NAME


def python_abi_tag() -> str:
    major, minor = sys.version_info[:2]
    return f"cp{major}{minor}"


def platform_tag() -> str:
    machine = platform.machine().lower()
    if "arm64" in machine or "aarch64" in machine:
        return "win_arm64"
    if sys.platform == "win32":
        return "win_amd64" if sys.maxsize > 2**32 else "win32"
    if sys.platform == "darwin":
        return "macosx_11_0_arm64" if "arm" in machine else "macosx_10_9_x86_64"
    return "manylinux2014_x86_64"


def _site_packages_of(python_home: Path) -> Path:
    return python_home / "Lib" / "site-packages"


def scan_system_dirs() -> list[Path]:
    """전역으로 설치된 kiwipiepy 후보 폴더를 모은다."""
    found: list[Path] = []
    seen: set[str] = set()

    def add(path: Path | None) -> None:
        if path is None:
            return
        key = str(path).lower()
        if key in seen:
            return
        seen.add(key)
        found.append(path)

    # 현재 인터프리터의 site-packages (개발 실행 시)
    for entry in sys.path:
        if entry and "site-packages" in entry:
            candidate = Path(entry)
            if (candidate / CORE_PACKAGE).is_dir() or (candidate / MODEL_PACKAGE).is_dir():
                add(candidate)

    # 사용자 site-packages (`pip install --user`)
    major, minor = sys.version_info[:2]
    appdata = os.environ.get("APPDATA")
    if appdata:
        # `pip install --user` 기본 위치
        add(Path(appdata) / "Python" / f"Python{major}{minor}" / "site-packages")

    # Windows 레지스트리에 등록된 Python 설치 위치
    for minor_tag in (minor, minor - 1, minor + 1):
        home = _registry_python_home(f"{major}.{minor_tag}")
        if home is not None:
            add(_site_packages_of(home))

    # 흔한 설치 경로
    for candidate in _common_python_homes(major, minor):
        add(_site_packages_of(candidate))

    return found


def _registry_python_home(tag: str) -> Path | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None

    keys = (
        (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\Python\PythonCore\{tag}\InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Python\PythonCore\{tag}\InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Python\PythonCore\{tag}\InstallPath"),
    )
    for hive, subkey in keys:
        try:
            with winreg.OpenKey(hive, subkey) as handle:
                value, _kind = winreg.QueryValueEx(handle, "ExecutablePath")
        except OSError:
            continue
        exe = Path(str(value))
        if exe.parent.name.lower() == "scripts":
            return exe.parent.parent
        return exe.parent
    return None


def _common_python_homes(major: int, minor: int) -> list[Path]:
    homes: list[Path] = []
    forms = (f"Python{major}{minor}", f"Python {major}.{minor}")
    for base in (
        os.environ.get("LOCALAPPDATA"),
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
    ):
        if not base:
            continue
        for form in forms:
            homes.append(Path(base) / "Programs" / form)
            homes.append(Path(base) / form)
    homes.append(Path(f"C:/Python{major}{minor}"))
    return homes


def common_dirs() -> list[Path]:
    """UI에서 제안할 설치 위치."""
    return [portable_dir(), user_dir()]


# ------------------------------------------------------------------- 검증
def validate_dir(path: Path) -> str | None:
    """런타임 폴더가 실제로 쓸 수 있는지 확인한다. 문제가 없으면 None."""
    if not path.is_dir():
        return "폴더가 없습니다"
    if not (path / CORE_PACKAGE / "__init__.py").is_file():
        return "kiwipiepy 패키지가 없습니다"

    model_dir = path / MODEL_PACKAGE
    model_file = model_dir / "__init__.py"
    if not model_dir.is_dir():
        return "kiwipiepy_model 패키지가 없습니다"
    if not model_file.is_file():
        return "kiwipiepy_model/__init__.py 가 없습니다"

    missing = [name for name in REQUIRED_MODEL_FILES if not (model_dir / name).is_file()]
    if missing:
        return f"모델 파일 누락: {', '.join(missing[:3])}"

    for dependency in RUNTIME_DEPENDENCIES:
        if not (path / dependency).is_dir():
            return f"{dependency} 패키지가 없습니다"

    extensions = [p for p in path.glob(f"{EXTENSION_MODULE}*.pyd")]
    if not extensions:
        extensions = [p for p in (path / CORE_PACKAGE).glob(f"{EXTENSION_MODULE}*.pyd")]
    if not extensions:
        return "확장 모듈(_kiwipiepy.pyd)이 없습니다"

    expected = python_abi_tag()
    tagged = [p for p in extensions if re.search(r"cp\d{2,}", p.name)]
    # 설치된 확장 모듈은 ABI 태그가 없는 이름(_kiwipiepy.pyd)일 수도 있다.
    # 태그가 있을 때만 우리 인터프리터와 비교한다.
    if tagged and not any(expected in p.name for p in tagged):
        return f"Python ABI 불일치({expected} 필요): {tagged[0].name}"
    return None


def model_problem() -> str | None:
    """import 가능한 kiwipiepy_model 기준으로 모델 파일을 확인한다."""
    try:
        import kiwipiepy_model  # 선택적 의존성
    except ImportError as exc:
        return f"kiwipiepy_model 패키지를 찾을 수 없습니다({exc})"

    getter = getattr(kiwipiepy_model, "get_model_path", None)
    try:
        if callable(getter):
            base = Path(str(getter()))
        else:
            module_file = str(getattr(kiwipiepy_model, "__file__", ""))
            base = Path(module_file).parent if module_file else Path()
    except Exception as exc:  # noqa: BLE001 - 모델 경로 확인 실패
        return f"모델 경로를 확인하지 못했습니다: {exc}"

    missing = [name for name in REQUIRED_MODEL_FILES if not (base / name).is_file()]
    if missing:
        return f"Kiwi 모델 파일이 없습니다({base}): {', '.join(missing)}"
    return None


# ------------------------------------------------------------------- 탐색
def _bundled_info() -> RuntimeInfo | None:
    """exe 안에 포함된 엔진 (full 빌드). 개발 실행·외부 런타임은 None."""
    if not getattr(sys, "frozen", False):
        return None
    try:
        import kiwipiepy  # 번들 여부 확인
    except ImportError:
        return None

    # sys.path에 연결된 외부 런타임도 import되므로, 실제 파일 위치로 구분한다.
    meipass = str(getattr(sys, "_MEIPASS", ""))
    module_file = str(getattr(kiwipiepy, "__file__", ""))
    if not meipass or not module_file.lower().startswith(meipass.lower()):
        return None

    problem = model_problem()
    if problem is not None:
        return None
    version = str(getattr(kiwipiepy, "__version__", ""))
    return RuntimeInfo(
        source=RuntimeSource.BUNDLED, path=None, version=version, detail="exe 내부 번들"
    )


def _dir_info(path: Path, source: RuntimeSource) -> RuntimeInfo | None:
    if validate_dir(path) is not None:
        return None
    return RuntimeInfo(source=source, path=path, version=installed_version(path), detail=str(path))


def _system_info() -> RuntimeInfo | None:
    for candidate in scan_system_dirs():
        info = _dir_info(candidate, RuntimeSource.SYSTEM)
        if info is not None:
            return info
    return None


def _candidate_sources(source: str) -> list[RuntimeSource]:
    if source == "auto":
        return [
            RuntimeSource.BUNDLED,
            RuntimeSource.PORTABLE,
            RuntimeSource.USER,
            RuntimeSource.SYSTEM,
        ]
    try:
        return [RuntimeSource(source)]
    except ValueError:
        return [
            RuntimeSource.BUNDLED,
            RuntimeSource.PORTABLE,
            RuntimeSource.USER,
            RuntimeSource.SYSTEM,
        ]


def resolve(source: str = "auto", custom_path: str = "") -> RuntimeInfo | None:
    """설정에 따라 사용할 런타임을 고른다. 없으면 None."""
    for candidate in _candidate_sources(source):
        info: RuntimeInfo | None = None
        if candidate is RuntimeSource.BUNDLED:
            info = _bundled_info()
        elif candidate is RuntimeSource.PORTABLE:
            info = _dir_info(portable_dir(), candidate)
        elif candidate is RuntimeSource.USER:
            info = _dir_info(user_dir(), candidate)
        elif candidate is RuntimeSource.SYSTEM:
            info = _system_info()
        elif candidate is RuntimeSource.CUSTOM and custom_path.strip():
            info = _dir_info(Path(custom_path.strip()), candidate)
        if info is not None:
            return info
    return None


def diagnose(source: str = "auto", custom_path: str = "") -> list[tuple[str, str, str]]:
    """찾지 못했을 때 이유를 보여주기 위한 목록."""
    rows: list[tuple[str, str, str]] = []
    for candidate in _candidate_sources(source):
        if candidate is RuntimeSource.BUNDLED:
            if _bundled_info() is not None:
                rows.append((candidate.value, "exe 내부", "사용 가능"))
            elif getattr(sys, "frozen", False):
                rows.append((candidate.value, "exe 내부", model_problem() or "사용 가능"))
            else:
                rows.append(
                    (candidate.value, "exe 내부", "포함되지 않음(개발 실행 또는 slim 빌드)")
                )
        elif candidate is RuntimeSource.SYSTEM:
            found = False
            for path in scan_system_dirs():
                if (path / CORE_PACKAGE).is_dir() or (path / MODEL_PACKAGE).is_dir():
                    found = True
                    rows.append((candidate.value, str(path), validate_dir(path) or "사용 가능"))
            if not found:
                rows.append((candidate.value, "site-packages", "kiwipiepy가 설치되어 있지 않음"))
        else:
            path = portable_dir() if candidate is RuntimeSource.PORTABLE else user_dir()
            if candidate is RuntimeSource.CUSTOM:
                path = Path(custom_path.strip()) if custom_path.strip() else Path("(지정 안 함)")
                if not custom_path.strip():
                    rows.append((candidate.value, str(path), "경로가 지정되지 않음"))
                    continue
            rows.append((candidate.value, str(path), validate_dir(path) or "사용 가능"))
    return rows


def _add_dll_dirs(paths: list[Path]) -> None:
    """frozen exe에서 외부 확장 모듈이 python313.dll 등을 찾을 수 있게 한다.

    onefile exe의 DLL 탐색 기준은 exe 폴더(_MEIPASS가 아님)이므로,
    번들 DLL이 있는 곳과 런타임 폴더를 직접 등록해야 한다.
    """
    if not hasattr(os, "add_dll_directory"):
        return
    for path in paths:
        if not path or not path.is_dir():
            continue
        with contextlib.suppress(OSError, AttributeError):
            os.add_dll_directory(str(path))


def dll_dirs(info: RuntimeInfo) -> list[Path]:
    """확장 모듈 로딩에 필요한 DLL 폴더 목록."""
    dirs: list[Path] = []
    if info.path is not None:
        dirs.append(info.path)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(Path(str(meipass)))
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).resolve().parent)
    return dirs


def activate(info: RuntimeInfo) -> RuntimeInfo:
    """런타임을 sys.path에 연결한다(번들은 그대로 둔다)."""
    _add_dll_dirs(dll_dirs(info))
    if info.path is None:
        return info
    prefixes = (CORE_PACKAGE, MODEL_PACKAGE, EXTENSION_MODULE)
    for mod_name in list(sys.modules):
        if mod_name in prefixes or any(mod_name.startswith(f"{pkg}.") for pkg in prefixes):
            sys.modules.pop(mod_name, None)
    entry = str(info.path)
    with contextlib.suppress(ValueError):
        sys.path.remove(entry)
    sys.path.insert(0, entry)
    importlib.invalidate_caches()
    return info


def installed_version(path: Path) -> str:
    """폴더에 설치된 kiwipiepy 버전(대략)."""
    for entry in path.glob("*.dist-info"):
        name = entry.name
        if name.lower().startswith(f"{CORE_PACKAGE}-"):
            return name.split("-", 1)[1].removesuffix(".dist-info")
    return ""


# ------------------------------------------------------------------- 설치
@dataclass
class InstallPlan:
    """내려받을 파일 정보."""

    package: str
    version: str
    filename: str
    url: str
    sha256: str
    kind: str = "wheel"  # wheel | sdist


def _fetch_json(url: str) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT) as response:
            payload = response.read()
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise RuntimeError_(f"인터넷에서 정보를 받지 못했습니다: {exc}") from exc
    try:
        data = json.loads(payload)
    except ValueError as exc:
        raise RuntimeError_("서버 응답을 해석하지 못했습니다.") from exc
    if not isinstance(data, dict):
        raise RuntimeError_("서버 응답 형식이 올바르지 않습니다.")
    return data


def _version_key(text: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", text)
    return tuple(int(part) for part in parts[:4]) or (0,)


def _wheel_tags(filename: str) -> tuple[str, str, str]:
    """`name-version-pytag-abitag-plat.whl` 에서 마지막 세 토큰을 꺼낸다."""
    if not filename.endswith(".whl"):
        return "", "", ""
    parts = filename[: -len(".whl")].split("-")
    if len(parts) < 5:
        return "", "", ""
    return parts[-3], parts[-2], parts[-1]


def _pick_core_wheel(files: list[dict]) -> dict | None:
    """이 인터프리터/플랫폼에서 쓸 수 있는 kiwipiepy 휠을 고른다.

    kiwipiepy는 cp39-abi3 처럼 **stable ABI(abi3)** 로 배포된다.
    abi3 휠은 최소 버전 이상이면 모두 호환되므로 두 경우를 함께 처리한다.
    """
    abi = python_abi_tag()
    plat = platform_tag()
    minor = sys.version_info.minor
    exact: list[dict] = []
    stable: list[tuple[int, dict]] = []

    for item in files:
        if item.get("packagetype") != "bdist_wheel":
            continue
        pytag, abitag, file_plat = _wheel_tags(str(item.get("filename", "")))
        if not file_plat or plat not in file_plat:
            continue
        if pytag == abi and abitag == abi:
            exact.append(item)
            continue
        if "abi3" in abitag.split("."):
            match = re.match(r"cp3(\d+)", pytag)
            if match and int(match.group(1)) <= minor:
                stable.append((int(match.group(1)), item))

    if exact:
        return exact[0]
    if stable:
        return max(stable, key=lambda pair: pair[0])[1]
    return None


def _pick_pure_wheel(files: list[dict]) -> dict | None:
    for item in files:
        if item.get("packagetype") == "bdist_wheel" and str(item.get("filename", "")).endswith(
            "-py3-none-any.whl"
        ):
            return item
    for item in files:
        if item.get("packagetype") == "bdist_wheel":
            return item
    return None


def _pick_sdist(files: list[dict]) -> dict | None:
    """kiwipiepy_model 은 휠 없이 sdist(tar.gz)로만 배포된다."""
    for item in files:
        if item.get("packagetype") == "sdist" and str(item.get("filename", "")).endswith(
            (".tar.gz", ".tgz")
        ):
            return item
    for item in files:
        if item.get("packagetype") == "sdist":
            return item
    for item in files:
        if item.get("packagetype") == "bdist_wheel":
            return item
    return None


def _parse_requirement(meta: dict) -> tuple[tuple[int, ...] | None, tuple[int, ...] | None]:
    """kiwipiepy 의 requires_dist 에서 kiwipiepy_model 범위를 뽑는다."""
    for line in meta.get("info", {}).get("requires_dist") or []:
        text = str(line).replace(" ", "")
        match = re.match(r"([A-Za-z0-9_.-]+)", text)
        if not match:
            continue
        name = re.sub(r"[-_.]+", "_", match.group(1)).lower()
        if name != MODEL_PACKAGE:
            continue
        low = re.search(r">=\s*([\d.]+)", text)
        high = re.search(r"<\s*([\d.]+)", text)
        return (
            _version_key(low.group(1)) if low else None,
            _version_key(high.group(1)) if high else None,
        )
    return None, None


def _choose_model_version(core_meta: dict, model_meta: dict | None = None) -> str:
    low, high = _parse_requirement(core_meta)
    meta = model_meta if model_meta is not None else _fetch_json(PYPI_JSON.format(package=MODEL_PACKAGE))
    releases = [key for key in meta.get("releases", {}) if meta["releases"][key]]
    if not releases:
        raise RuntimeError_("kiwipiepy_model 배포본을 찾지 못했습니다.")
    for candidate in sorted(releases, key=_version_key, reverse=True):
        version = _version_key(candidate)
        if low is not None and version < low:
            continue
        if high is not None and version >= high:
            continue
        return candidate
    return max(releases, key=_version_key)


def _check_cancelled(cancelled: Callable[[], bool] | None, label: str = "Kiwi 엔진") -> None:
    if cancelled is not None and cancelled():
        raise DownloadCancelled(f"{label}: 사용자가 취소했습니다.")


def plan_dependency(
    package: str,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> InstallPlan:
    """단일 패키지(의존성)의 최신 적합 배포본을 고른다."""
    _check_cancelled(cancelled, package)
    meta = _fetch_json(PYPI_JSON.format(package=package))
    version = str(meta.get("info", {}).get("version", ""))
    files = meta.get("releases", {}).get(version, [])
    chosen = _pick_core_wheel(files) or _pick_pure_wheel(files) or _pick_sdist(files)
    if chosen is None:
        raise RuntimeError_(f"{package} {version} 배포본을 찾지 못했습니다.")
    kind = "wheel" if chosen.get("packagetype") == "bdist_wheel" else "sdist"
    return InstallPlan(
        package,
        version,
        str(chosen["filename"]),
        str(chosen["url"]),
        str(chosen.get("digests", {}).get("sha256", "")),
        kind=kind,
    )


def plan_install(
    version: str | None = None,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> list[InstallPlan]:
    """내려받을 휠 목록을 결정한다(버전별 메타데이터 기준)."""
    _check_cancelled(cancelled)
    if not version:
        version = str(_fetch_json(PYPI_JSON.format(package=CORE_PACKAGE))["info"]["version"])
    _check_cancelled(cancelled)
    core_meta = _fetch_json(f"https://pypi.org/pypi/{CORE_PACKAGE}/{version}/json")
    files = list(core_meta.get("urls") or []) + list(core_meta.get("releases", {}).get(version, []))
    wheel = _pick_core_wheel(files)
    if wheel is None:
        raise RuntimeError_(
            f"kiwipiepy {version} 에 이 PC에 맞는 휠이 없습니다 "
            f"(필요: {python_abi_tag()}/{platform_tag()})."
        )

    _check_cancelled(cancelled)
    model_meta = _fetch_json(PYPI_JSON.format(package=MODEL_PACKAGE))
    model_version = _choose_model_version(core_meta, model_meta)
    model_files = model_meta.get("releases", {}).get(model_version, [])
    model_file = _pick_sdist(model_files)
    if model_file is None:
        raise RuntimeError_(f"kiwipiepy_model {model_version} 배포본을 찾지 못했습니다.")
    model_kind = "wheel" if model_file.get("packagetype") == "bdist_wheel" else "sdist"

    return [
        InstallPlan(
            CORE_PACKAGE,
            version,
            str(wheel["filename"]),
            str(wheel["url"]),
            str(wheel.get("digests", {}).get("sha256", "")),
            kind="wheel",
        ),
        InstallPlan(
            MODEL_PACKAGE,
            model_version,
            str(model_file["filename"]),
            str(model_file["url"]),
            str(model_file.get("digests", {}).get("sha256", "")),
            kind=model_kind,
        ),
        *(plan_dependency(name, cancelled=cancelled) for name in RUNTIME_DEPENDENCIES),
    ]


def _report(progress: ProgressFn | None, message: str, fraction: float) -> None:
    if progress is not None:
        progress(message, max(0.0, min(1.0, fraction)))


def _download(
    plan: InstallPlan,
    target: Path,
    progress: ProgressFn | None,
    base: float,
    span: float,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    if cancelled is not None and cancelled():
        raise DownloadCancelled(f"{plan.package}: 사용자가 취소했습니다.")
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    request = urllib.request.Request(plan.url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
            total = int(response.headers.get("Content-Length") or 0)
            received = 0
            with target.open("wb") as handle:
                while True:
                    if cancelled is not None and cancelled():
                        raise DownloadCancelled(f"{plan.package}: 사용자가 취소했습니다.")
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    handle.write(chunk)
                    digest.update(chunk)
                    received += len(chunk)
                    if total:
                        _report(
                            progress,
                            f"{plan.package} {plan.version} 내려받는 중… {received * 100 // total}%",
                            base + span * (received / total),
                        )
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise RuntimeError_(f"{plan.package} 내려받기 실패: {exc}") from exc

    if plan.sha256 and digest.hexdigest() != plan.sha256:
        raise RuntimeError_(f"{plan.package} 무결성 검사 실패(체크섬 불일치).")


def _extract(wheel: Path, destination: Path) -> None:
    try:
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(destination)
    except (zipfile.BadZipFile, OSError) as exc:
        raise RuntimeError_(f"{wheel.name} 압축 해제 실패: {exc}") from exc


def _find_model_package(root: Path) -> Path | None:
    """sdist 안에서 실제 kiwipiepy_model 패키지 폴더를 찾는다."""
    for candidate in sorted(root.rglob(MODEL_PACKAGE)):
        if not candidate.is_dir():
            continue
        if not (candidate / "__init__.py").is_file():
            continue
        if all((candidate / name).is_file() for name in REQUIRED_MODEL_FILES[:4]):
            return candidate
    return None


def _extract_sdist(archive: Path, destination: Path) -> None:
    """kiwipiepy_model sdist(tar.gz)에서 패키지 폴더만 꺼내 놓는다."""
    with tempfile.TemporaryDirectory(prefix="kiwitrim_sdist_") as tmp:
        try:
            with tarfile.open(archive) as tar:
                tar.extractall(tmp, filter="data")
        except (tarfile.TarError, OSError) as exc:
            raise RuntimeError_(f"{archive.name} 압축 해제 실패: {exc}") from exc

        found = _find_model_package(Path(tmp))
        if found is None:
            raise RuntimeError_(f"{archive.name} 안에서 {MODEL_PACKAGE} 패키지를 찾지 못했습니다.")
        try:
            shutil.copytree(found, destination / MODEL_PACKAGE, dirs_exist_ok=True)
        except OSError as exc:
            raise RuntimeError_(f"모델 파일 복사 실패: {exc}") from exc


def _rmtree(path: Path) -> None:
    try:
        shutil.rmtree(path)
    except OSError as exc:
        _LOGGER.debug("폴더를 지우지 못했습니다: %s (%s)", path, exc)


def install(
    target: Path,
    *,
    version: str | None = None,
    source: RuntimeSource = RuntimeSource.PORTABLE,
    progress: ProgressFn | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> RuntimeInfo:
    """휠을 내려받아 target 폴더에 런타임을 설치한다."""
    _check_cancelled(cancelled)
    target = Path(target)
    plan = plan_install(version, cancelled=cancelled) if cancelled is not None else plan_install(version)
    _report(progress, "설치 준비 중…", 0.02)

    staging = target.with_name(target.name + ".new")
    backup = target.with_name(target.name + ".old")
    _rmtree(staging)
    _rmtree(backup)

    moved_backup = False
    try:
        staging.mkdir(parents=True, exist_ok=True)
        wheels = staging / "_wheels"
        step = 0.85 / max(1, len(plan))
        for index, item in enumerate(plan):
            if cancelled is not None and cancelled():
                raise DownloadCancelled("Kiwi 엔진: 사용자가 취소했습니다.")
            base = 0.05 + index * step
            _download(
                item,
                wheels / item.filename,
                progress,
                base,
                step * 0.85,
                cancelled=cancelled,
            )
            if cancelled is not None and cancelled():
                raise DownloadCancelled("Kiwi 엔진: 사용자가 취소했습니다.")
            _report(progress, f"{item.package} 설치 중…", base + step * 0.9)
            if item.kind == "sdist":
                _extract_sdist(wheels / item.filename, staging)
            else:
                _extract(wheels / item.filename, staging)
        _rmtree(wheels)

        problem = validate_dir(staging)
        if problem is not None:
            raise RuntimeError_(f"설치 결과가 올바르지 않습니다: {problem}")
        _check_cancelled(cancelled)

        if target.exists():
            try:
                target.rename(backup)
                moved_backup = True
            except OSError as exc:
                raise RuntimeError_(f"기존 폴더를 옮기지 못했습니다: {exc}") from exc
        try:
            staging.rename(target)
        except OSError as exc:
            if moved_backup and backup.exists() and not target.exists():
                with contextlib.suppress(OSError):
                    backup.rename(target)
            raise RuntimeError_(f"새 런타임을 배치하지 못했습니다: {exc}") from exc
        _rmtree(backup)
    except BaseException:
        _rmtree(staging)
        raise

    _report(progress, "설치 완료", 1.0)
    return RuntimeInfo(
        source=source,
        path=target,
        version=plan[0].version,
        detail=str(target),
    )


def ensure_engine(
    progress: ProgressFn | None = None,
    version: str | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[RuntimeInfo | None, str]:
    """쓸 수 있는 엔진이 없으면 **내려받아 설치**한다. (정보, 오류 메시지)

    설치 위치는 exe 옆 `kiwi_runtime`(쓰기 가능하면), 아니면 사용자 폴더다.
    버전은 고정한다(네이티브 확장을 실행 시점에 받아 로드하므로 재현성이 중요).
    """
    info = resolve()
    if info is not None:
        return info, ""
    if cancelled is not None and cancelled():
        raise DownloadCancelled("Kiwi 엔진: 사용자가 취소했습니다.")

    pinned = (version or DEFAULT_VERSION).strip() or DEFAULT_VERSION
    if is_writable_dir(app_dir()):
        target, source = portable_dir(), RuntimeSource.PORTABLE
    else:
        target, source = user_dir(), RuntimeSource.USER
    try:
        if cancelled is not None:
            installed = install(
                target, version=pinned, source=source, progress=progress, cancelled=cancelled
            )
        else:
            installed = install(target, version=pinned, source=source, progress=progress)
    except (RuntimeError_, OSError) as exc:
        return None, str(exc)
    return installed, ""


def describe_resolution(source: str = "auto", custom_path: str = "") -> str:
    """상태 표시줄용 한 줄 요약."""
    info = resolve(source, custom_path)
    if info is None:
        return "Kiwi 엔진 없음 — [Kiwi 엔진]에서 설치하세요"
    return info.describe()


# --------------------------------------------------------------- ASCII 경로
# Kiwi의 C++ 로더는 모델 경로를 ANSI로 열기 때문에 한글·유니코드 경로에서
# "Cannot open extract.mdl" 로 실패한다(프로세스 크래시로 이어질 수 있음).
# 그래서 비ASCII 경로면 ASCII 사본을 만들어 그쪽을 쓴다.


def is_ascii_path(path: Path) -> bool:
    return str(path).isascii()


def ascii_roots() -> list[Path]:
    """모델 사본을 둘 수 있는 ASCII 경로 후보."""
    roots: list[Path] = []
    public = os.environ.get("PUBLIC")
    if public:
        roots.append(Path(public) / APP_DIR_NAME / "model")
    program_data = os.environ.get("PROGRAMDATA")
    if program_data:
        roots.append(Path(program_data) / APP_DIR_NAME / "model")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / APP_DIR_NAME / "model")
    temp = os.environ.get("TEMP") or os.environ.get("TMP")
    if temp:
        roots.append(Path(temp) / APP_DIR_NAME / "model")
    return [root for root in roots if is_ascii_path(root)]


def _model_signature(model_dir: Path) -> str:
    """모델 폴더 동일성 판단용(경로 + 핵심 파일 크기/시각)."""
    parts = [str(model_dir).lower()]
    for name in REQUIRED_MODEL_FILES:
        target = model_dir / name
        try:
            stat = target.stat()
        except OSError:
            parts.append(f"{name}:-")
        else:
            parts.append(f"{name}:{stat.st_size}:{int(stat.st_mtime)}")
    return "|".join(parts)


def _mirror_is_current(marker: Path, root: Path, signature: str) -> bool:
    """기존 사본이 지금 모델과 같은 버전인지 확인한다."""
    try:
        stored = marker.read_text(encoding="utf-8")
    except OSError:
        return False
    if stored != signature:
        return False
    return all((root / name).is_file() for name in REQUIRED_MODEL_FILES)


def ascii_mirror(model_dir: Path) -> Path | None:
    """모델 폴더를 ASCII 경로로 복사(또는 기존 사본 재사용)한다."""
    signature = _model_signature(model_dir)
    for root in ascii_roots():
        marker = root / ".source.txt"
        if _mirror_is_current(marker, root, signature):
            return root

        staging = root.with_name(root.name + ".new")
        _rmtree(staging)
        try:
            staging.mkdir(parents=True, exist_ok=True)
            for item in model_dir.iterdir():
                if item.is_file():
                    shutil.copy2(item, staging / item.name)
            (staging / ".source.txt").write_text(signature, encoding="utf-8")
            _rmtree(root)
            staging.rename(root)
        except OSError as exc:
            _LOGGER.debug("모델 사본 생성 실패(%s): %s", root, exc)
            _rmtree(staging)
            continue
        return root
    return None


def prepare_model_dir(model_dir: Path | None) -> tuple[Path | None, str]:
    """Kiwi에 넘길 모델 폴더를 준비한다. (경로, 안내문)을 돌려준다."""
    if model_dir is None:
        return None, "모델 폴더를 찾지 못했습니다"
    if not model_dir.is_dir():
        return None, f"모델 폴더가 없습니다: {model_dir}"
    if is_ascii_path(model_dir):
        return model_dir, ""

    mirror = ascii_mirror(model_dir)
    if mirror is None:
        return None, (
            "모델 경로에 한글/유니코드가 포함되어 있습니다"
            f"({model_dir}). Kiwi는 이런 경로를 읽지 못하며, "
            "ASCII 사본을 만들 수 있는 위치도 없습니다."
        )
    return mirror, f"경로에 한글이 있어 모델을 복사해 사용합니다: {mirror}"


def model_dir_for(info: RuntimeInfo | None) -> Path | None:
    """런타임 정보에서 실제 모델 폴더를 찾는다."""
    if info is not None and info.path is not None:
        candidate = info.path / MODEL_PACKAGE
        if (candidate / "__init__.py").is_file():
            return candidate
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(str(meipass)) / MODEL_PACKAGE
        if (candidate / "__init__.py").is_file():
            return candidate
    try:
        import kiwipiepy_model  # 선택적 의존성
    except ImportError:
        return None
    getter = getattr(kiwipiepy_model, "get_model_path", None)
    if callable(getter):
        with contextlib.suppress(Exception):
            return Path(str(getter()))
    module_file = str(getattr(kiwipiepy_model, "__file__", ""))
    return Path(module_file).parent if module_file else None

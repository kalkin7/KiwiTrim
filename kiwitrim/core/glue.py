"""줄 잇기 엔진 (Kiwi 형태소 분석 기반).

하드랩된 줄을 이어붙일 때 무조건 공백을 넣으면 "남 자가"처럼 깨진다.
Kiwi의 glue()는 문맥을 보고 "남자가"와 "푼텐 사막"을 구분한다.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Collection
from enum import Enum
from pathlib import Path

from .corpus import CorpusIndex
from .glossary import default_path, read_glossary
from .runtime import (
    REQUIRED_MODEL_FILES,
    model_dir_for,
    prepare_model_dir,
)
from .storage import file_stamp


class GlueMode(str, Enum):
    """접합점 처리 방식."""

    KIWI = "kiwi"
    SPACE = "space"
    NOSPACE = "nospace"


GLUE_MODE_CHOICES: tuple[tuple[str, str], ...] = (
    (GlueMode.KIWI.value, "Kiwi 판정 (권장)"),
    (GlueMode.SPACE.value, "항상 띄우기"),
    (GlueMode.NOSPACE.value, "항상 붙이기"),
)
GLUE_MODE_LABELS: dict[str, str] = dict(GLUE_MODE_CHOICES)

CacheKey = tuple[str, ...]
CacheValue = tuple[str, tuple[bool, ...]]


def join_parts(parts: list[str], flags: tuple[bool, ...]) -> str:
    """접합 플래그(True=공백)로 조각을 이어붙인다."""
    out = [parts[0]]
    for part, flag in zip(parts[1:], flags):
        if flag:
            out.append(" ")
        out.append(part)
    return "".join(out)


class GlueEngine:
    """Kiwi 호출을 감싸고, 실패하면 안전한 기본값으로 물러난다."""

    def __init__(
        self,
        mode: str = GlueMode.KIWI.value,
        cache_size: int = 4096,
        corpus: CorpusIndex | None = None,
    ) -> None:
        self._mode = GlueMode(mode)
        self._kiwi: object | None = None
        self._lock = threading.RLock()
        self._cache: OrderedDict[CacheKey, CacheValue] = OrderedDict()
        self._cache_size = max(0, cache_size)
        self._corpus = corpus
        self._lexicon: frozenset[str] = frozenset()
        self._glossary: frozenset[str] = frozenset()
        self._evidence: frozenset[str] = frozenset()
        self.corpus_joins = 0
        self.glossary_words = 0
        self.lexicon_source = ""
        self._glossary_key: tuple[tuple[str, tuple[int, int] | None], ...] | None = None
        self._learned: set[str] = set()
        self.warmup_error: str | None = None
        self._model_path: Path | None = None
        self.model_note = ""

    @property
    def mode(self) -> GlueMode:
        return self._mode

    @property
    def ready(self) -> bool:
        return self._kiwi is not None

    @property
    def model_dir(self) -> Path | None:
        """Kiwi에 넘긴 모델 폴더(비ASCII 경로면 사본)."""
        return self._model_path

    def set_mode(self, mode: str) -> None:
        """판정 방식을 바꾼다. 방식이 바뀌면 캐시된 접합 결과는 쓸 수 없다."""
        with self._lock:
            resolved = GlueMode(mode)
            if resolved is not GlueMode.KIWI:
                self.warmup_error = None
            if resolved is self._mode:
                return
            self._mode = resolved
            self._cache.clear()

    @property
    def corpus(self) -> CorpusIndex | None:
        return self._corpus

    def set_corpus(self, corpus: CorpusIndex | None) -> None:
        """시리즈 표기 인덱스를 연결한다(캐시 무효화 포함)."""
        with self._lock:
            if corpus is self._corpus:
                return
            self._corpus = corpus
            self.corpus_joins = 0
            self._cache.clear()

    def set_lexicon(self, words: Collection[str], source: str = "") -> None:
        """일반어 사전(우리말샘 명사 목록)을 접합 판정 근거로 연결한다."""
        lexicon = frozenset(words)
        with self._lock:
            self.lexicon_source = source if lexicon else ""
            if lexicon == self._lexicon:
                return
            self._lexicon = lexicon
            self._refresh_evidence()

    def set_glossary(self, words: Collection[str]) -> None:
        """용어집을 접합 판정 근거로 연결한다(Kiwi 사전은 건드리지 않는다)."""
        glossary = frozenset(words)
        with self._lock:
            if glossary == self._glossary:
                return
            self._glossary = glossary
            self.glossary_words = len(glossary)
            self._refresh_evidence()

    @property
    def lexicon_words(self) -> frozenset[str]:
        """연결된 일반어 사전(우리말샘) 단어 집합."""
        return self._lexicon

    def extend_glossary(self, words: Collection[str]) -> None:
        """이번 실행에서 새로 학습한 단어를 **메모리 근거**에만 더한다.

        같은 배치의 다음 파일이 학습 결과를 바로 쓸 수 있게 한다(디스크 반영은
        저장이 성공한 뒤 `cleaner`가 한다).
        """
        extra = frozenset(words)
        if not extra:
            return
        with self._lock:
            merged = self._glossary | extra
            if merged == self._glossary:
                return
            self._glossary = merged
            self.glossary_words = len(merged)
            self._refresh_evidence()

    def fork(self) -> GlueEngine:
        """Kiwi 인스턴스는 공유하고 근거·캐시는 **독립**인 엔진을 만든다(미리보기용).

        미리보기가 공유 엔진의 코퍼스·용어집·사전 캐시를 바꾸면 이후 배치 판정이 오염된다.
        """
        clone = GlueEngine(self._mode, cache_size=self._cache_size)
        with self._lock:
            clone._kiwi = self._kiwi
            clone._model_path = self._model_path
            clone.model_note = self.model_note
        return clone

    def adopt_backend(self, other: GlueEngine) -> None:
        """fork된 엔진에서 준비된 Kiwi 인스턴스·워밍업 결과만 이어받는다.

        코퍼스·용어집·사전·접합 캐시는 건드리지 않는다(I26 격리 유지).
        """
        if other is self:
            return
        with other._lock:
            kiwi = other._kiwi
            model_path = other._model_path
            model_note = other.model_note
            warmup_error = other.warmup_error
        with self._lock:
            if self._kiwi is None and kiwi is not None:
                self._kiwi = kiwi
                self._model_path = model_path
                self.model_note = model_note
                self.warmup_error = None
            elif self._kiwi is None and self._mode is GlueMode.KIWI and warmup_error:
                self.warmup_error = warmup_error

    def clear_glossary(self) -> None:
        """용어집 근거와 로드 키를 **함께** 비운다.

        키를 지우지 않으면 학습을 껐다 켤 때 같은 경로를 이미 읽은 것으로보고
        빈 상태가 유지된다(이전 시리즈 잔류와 같은 종류의 버그).
        """
        with self._lock:
            self._glossary_key = None
            self._glossary = frozenset()
            self.glossary_words = 0
            self._refresh_evidence()

    def _refresh_evidence(self) -> None:
        """근거 집합(사전 + 용어집)을 다시 만들고 캐시를 비운다(락 보유 전제)."""
        self._evidence = self._lexicon | self._glossary
        self._cache.clear()

    def load_glossary(
        self,
        paths: Path | list[Path] | None = None,
        force: bool = False,
    ) -> int:
        """용어집을 읽어 **판정 근거로만** 연결한다(Kiwi 사전 주입 없음).

        여러 파일을 주면 합쳐서 쓴다(시리즈 용어집 + 이전 전역 용어집).
        경로 묶음이 바뀌면(다른 시리즈로 이동) 자동으로 다시 읽는다 —
        이전 시리즈의 용어집이 다음 시리즈 판정에 남아 있지 않게 한다.
        시리즈 용어집으로 전역 용어집을 복사하지는 않는다(`migrate_legacy`는 앱 시작 시 1회).
        """
        if paths is None:
            targets = [default_path()]
        elif isinstance(paths, Path):
            targets = [paths]
        else:
            targets = list(paths)
        key = tuple((str(target), file_stamp(target)) for target in targets)
        with self._lock:
            if not force and key == self._glossary_key:
                return self.glossary_words
            words: set[str] = set()
            for target in targets:
                words.update(read_glossary(target))
            self._glossary_key = key
            self.set_glossary(words)
            return self.glossary_words

    @property
    def backend(self) -> object | None:
        """Kiwi 인스턴스(없으면 None). 고유어 수집 등 부가 분석용."""
        return self._kiwi
    def take_learned_words(self) -> list[str]:
        """이번 처리에서 시리즈 표기로 확인된 단어를 꺼내고 비운다."""
        with self._lock:
            words = sorted(self._learned)
            self._learned.clear()
            return words

    def configure_model(self, model_dir: Path | None) -> str:
        """모델 폴더를 지정한다. 비ASCII 경로면 사본을 준비하고 안내문을 돌려준다."""
        resolved, note = prepare_model_dir(model_dir)
        with self._lock:
            self._model_path = resolved
            self.model_note = note
        return note

    def _resolve_model_path(self) -> tuple[Path | None, str]:
        if self._model_path is not None:
            return self._model_path, self.model_note
        resolved, note = prepare_model_dir(model_dir_for(None))
        self._model_path = resolved
        self.model_note = note
        return resolved, note

    def warmup(self) -> bool:
        """Kiwi를 메모리에 올린다. 실패하면 공백 모드로 자동 전환한다."""
        with self._lock:
            if self._mode is not GlueMode.KIWI:
                return False
            if self._kiwi is not None:
                return True
            try:
                from kiwipiepy import Kiwi
            except ImportError as exc:
                self._fallback(f"kiwipiepy를 불러오지 못했습니다: {exc}")
                return False

            model_dir, note = self._resolve_model_path()
            if model_dir is None:
                self._fallback(
                    f"{note or '모델 폴더를 찾지 못했습니다'} → '항상 띄우기'로 대체합니다."
                )
                return False
            missing = [name for name in REQUIRED_MODEL_FILES if not (model_dir / name).is_file()]
            if missing:
                self._fallback(
                    f"Kiwi 모델 파일이 없습니다({model_dir}): {', '.join(missing[:3])}"
                    " → '항상 띄우기'로 대체합니다."
                )
                return False

            try:
                # 모델 경로를 명시해야 안전하다(기본 탐색은 설치 형태에 따라 실패한다).
                self._kiwi = Kiwi(model_path=str(model_dir))
            except Exception as exc:  # noqa: BLE001 - 네이티브 초기화 실패
                self._fallback(f"Kiwi 초기화 실패: {exc}")
                return False
            self.warmup_error = None
            return True

    def _fallback(self, message: str) -> None:
        self.warmup_error = message
        self._mode = GlueMode.SPACE

    def glue(self, lines: list[str]) -> tuple[str, tuple[bool, ...]]:
        """줄 목록을 이어붙이고, 접합점마다 공백을 넣었는지 함께 돌려준다."""
        if not lines:
            return "", ()
        if len(lines) == 1:
            return lines[0], ()

        key: CacheKey = tuple(lines)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached

        result = self._glue_uncached(lines)

        with self._lock:
            if self._cache_size:
                self._cache[key] = result
                while len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
        return result

    def _glue_uncached(self, lines: list[str]) -> CacheValue:
        mode = self._mode
        if mode is GlueMode.KIWI and self._kiwi is not None:
            try:
                with self._lock:
                    joined, insertions = self._kiwi.glue(  # type: ignore[attr-defined]
                        lines, return_space_insertions=True
                    )
                    flags = tuple(bool(flag) for flag in insertions)
                    adjusted = self._apply_corpus(lines, flags)
            except Exception as exc:  # noqa: BLE001 - 분석 실패는 공백으로 대체
                self._fallback(f"Kiwi 분석 실패: {exc}")
            else:
                if adjusted != flags:
                    joined = join_parts(lines, adjusted)
                return joined, adjusted

        flags = mode is not GlueMode.NOSPACE
        separator = " " if flags else ""
        return separator.join(lines), tuple(flags for _ in range(len(lines) - 1))

    def _apply_corpus(self, lines: list[str], flags: tuple[bool, ...]) -> tuple[bool, ...]:
        """Kiwi가 띄운 접합점만 시리즈 표기 근거로 다시 판단한다."""
        corpus = self._corpus
        if corpus is None or not corpus.ready or self._kiwi is None:
            return flags
        adjusted = corpus.adjust(
            self._kiwi, lines, flags, found=self._learned, extra_words=self._evidence
        )
        if adjusted != flags:
            self.corpus_joins += sum(1 for before, after in zip(flags, adjusted) if before and not after)
        return adjusted

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def reset(self) -> None:
        """런타임(엔진 위치)이 바뀌었을 때 Kiwi 인스턴스를 버린다."""
        with self._lock:
            self._kiwi = None
            self._model_path = None
            self.model_note = ""
            self.warmup_error = None
            self.corpus_joins = 0
            self.glossary_words = 0
            self._glossary_key = None
            self._lexicon = frozenset()
            self.lexicon_source = ""
            self._glossary = frozenset()
            self._evidence = frozenset()
            self._learned.clear()
            self._cache.clear()

    def describe(self) -> str:
        """UI 상태 표시용 문구."""
        if self._mode is GlueMode.KIWI:
            if self._kiwi is not None:
                return "Kiwi 판정"
            return "Kiwi 대기 중"
        if self._mode is GlueMode.SPACE:
            return "항상 띄우기"
        return "항상 붙이기"

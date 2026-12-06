"""인코딩·줄바꿈 감지와 출력 변환.

이 프로젝트의 원본 txt는 UTF-8과 CP949(EUC-KR)가 뒤섞여 있다.
읽을 때는 자동 판별하고, 쓸 때는 사용자가 고른 값을 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass

UTF8_BOM = b"\xef\xbb\xbf"
CRLF = "\r\n"
LF = "\n"

ENCODING_SAME = "same"
ENCODING_UTF8 = "utf-8"
ENCODING_UTF8_SIG = "utf-8-sig"
ENCODING_CP949 = "cp949"

ENCODING_CHOICES: tuple[tuple[str, str], ...] = (
    (ENCODING_SAME, "원본과 동일"),
    (ENCODING_UTF8, "UTF-8"),
    (ENCODING_UTF8_SIG, "UTF-8 (BOM)"),
    (ENCODING_CP949, "CP949 (EUC-KR)"),
)

NEWLINE_SAME = "same"
NEWLINE_CRLF = "crlf"
NEWLINE_LF = "lf"

NEWLINE_CHOICES: tuple[tuple[str, str], ...] = (
    (NEWLINE_SAME, "원본과 동일"),
    (NEWLINE_CRLF, "CRLF (Windows)"),
    (NEWLINE_LF, "LF (Unix/eBook)"),
)

_ENCODING_LABELS = {
    ENCODING_UTF8: "UTF-8",
    ENCODING_UTF8_SIG: "UTF-8 BOM",
    ENCODING_CP949: "CP949",
}


class EncodingError(RuntimeError):
    """선택한 인코딩으로 텍스트를 저장할 수 없을 때."""


@dataclass(frozen=True)
class DecodedText:
    """디코드 결과와 원본 서식 정보."""

    text: str
    encoding: str
    newline: str
    had_bom: bool
    lossy: bool = False

    @property
    def label(self) -> str:
        return _ENCODING_LABELS.get(self.encoding, self.encoding.upper())


def detect_newline(text: str) -> str:
    """더 많이 쓰인 개행 문자를 반환한다."""
    crlf = text.count(CRLF)
    lf = text.count(LF) - crlf
    return CRLF if crlf > lf else LF


def _try_decode(
    data: bytes,
    encoding: str,
    *,
    had_bom: bool = False,
    reported_as: str | None = None,
) -> DecodedText | None:
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        return None
    return DecodedText(
        text=text,
        encoding=reported_as or encoding,
        newline=detect_newline(text),
        had_bom=had_bom,
    )


def decode_bytes(data: bytes) -> DecodedText:
    """바이트를 되도록 손실 없이 문자열로 바꾼다."""
    if data.startswith(UTF8_BOM):
        with_bom = _try_decode(
            data[len(UTF8_BOM) :],
            ENCODING_UTF8,
            had_bom=True,
            reported_as=ENCODING_UTF8_SIG,
        )
        if with_bom is not None:
            return with_bom

    for candidate in (ENCODING_UTF8, ENCODING_CP949):
        decoded = _try_decode(data, candidate)
        if decoded is not None:
            return decoded

    # 최후 수단: 읽을 수 있는 부분만 살린다.
    text = data.decode(ENCODING_UTF8, errors="replace")
    return DecodedText(text, ENCODING_UTF8, detect_newline(text), False, lossy=True)


def resolve_encoding(choice: str, source: DecodedText) -> str:
    """'same'이면 원본 인코딩을, 아니면 선택값을 돌려준다."""
    if choice == ENCODING_SAME:
        return source.encoding
    return choice


def resolve_newline(choice: str, source: DecodedText) -> str:
    """'same'이면 원본 개행을, 아니면 선택값을 돌려준다."""
    if choice == NEWLINE_SAME:
        return source.newline
    if choice == NEWLINE_CRLF:
        return CRLF
    return LF


def encode_text(text: str, encoding: str, newline: str) -> bytes:
    """내부 표현(LF)을 지정 인코딩/개행 바이트로 바꾼다."""
    normalized = text.replace(CRLF, LF)
    if newline == CRLF:
        normalized = normalized.replace(LF, CRLF)

    try:
        if encoding == ENCODING_UTF8_SIG:
            return UTF8_BOM + normalized.encode(ENCODING_UTF8)
        return normalized.encode(encoding)
    except UnicodeEncodeError as exc:
        bad = exc.object[exc.start : exc.end]
        label = _ENCODING_LABELS.get(encoding, encoding)
        raise EncodingError(f"{label}로 저장할 수 없는 문자({bad!r})가 있습니다.") from exc


def format_bytes(size: int) -> str:
    """사람이 읽는 용량 문자열."""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.2f} MB"

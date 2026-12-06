#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
한글 소설 TXT 하드 래핑 정리 스크립트 (Kiwi glue 기반)

LuxuryTrim 같은 옛날 트리머보다 나은 점:
  - 줄을 이을 때 무조건 공백을 넣지 않고, Kiwi 형태소 분석으로
    "남/자가 -> 남자가"는 붙이고 "푼텐/사막 -> 푼텐 사막"은 띄웁니다.
  - 제목·시(詩) 줄·대사 줄은 건드리지 않고, 문단만 이어 붙입니다.
  - 인코딩을 자동 판별합니다 (UTF-8 / CP949(EUC-KR)).
  - 원본 백업, 작업 전/후 줄 수·용량을 출력합니다.

사용법 (Windows / Mac / Linux 동일):
  1) pip install kiwipiepy
  2) python kiwi_txt_cleaner.py 00.txt
     -> 같은 폴더에 00-cleaned.txt 가 생기고, 원본은 00.txt.bak 으로 백업됩니다.
  3) 여러 파일: python kiwi_txt_cleaner.py *.txt
     폴더 전체: python kiwi_txt_cleaner.py --dir 소설폴더

옵션:
  --out-dir 폴더      정리본을 따로 모을 폴더 (기본값: 원본과 같은 폴더)
  --no-backup        원본 백업을 만들지 않음
  --out-encoding utf-8|cp949   출력 인코딩 (기본값: utf-8, 이북리더기 권장)
  --dry-run          파일은 쓰지 않고 통계만 출력
"""

import argparse
import re
import shutil
import sys
from pathlib import Path

# 마침표 뒤에 바로 한글이 오면 공백이 빠진 경우 (Kiwi glue가 가끔 놓치는 4곳 유형)
_PERIOD_NO_SPACE = re.compile(r"([.?!])([가-힣])")
_MULTI_SPACE = re.compile(r" {2,}")


def detect_encoding(data: bytes) -> str:
    """UTF-8이면 UTF-8, 아니면 CP949(EUC-KR)로 읽는다."""
    try:
        data.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        data.decode("cp949")
        return "cp949"
    except UnicodeDecodeError:
        return "utf-8"  # 최후 수단: errors='replace'로 읽는다


def segment_paragraphs(lines):
    """원본 줄들을 문단(이어 붙일 단위)으로 나눈다.

    이 파일들의 규칙 (00.txt에서 확인):
      - 빈 줄: 구역 구분 (문단은 여기서 끊긴다)
      - 앞 2칸 띄운 줄: 새 문단의 첫 줄
      - 앞 1칸 띄운 줄: 앞 문단의 이어지는 줄 (하드 래핑)
      - 앞 4칸 이상 띄운 줄: 가운데 정렬된 제목·시 줄 -> 따로 둔다
      - '///'로 시작하는 줄: 구분 표시 -> 따로 둔다
    """
    paras = []
    cur = None

    def flush():
        nonlocal cur
        if cur:
            paras.append(cur)
            cur = None

    for raw in lines:
        if not raw.strip():
            flush()
            continue
        stripped = raw.strip()
        lead = len(raw) - len(raw.lstrip(" "))
        if stripped.startswith("///") or lead >= 4:
            flush()
            paras.append([stripped])
        elif lead >= 2:
            flush()
            cur = [stripped]
        else:  # 0~1칸: 앞 문단의 이어지는 줄
            if cur is None:
                cur = [stripped]
            else:
                cur.append(stripped)
    flush()
    return paras


def clean_text(text: str, kiwi) -> tuple[str, dict]:
    """텍스트 전체를 정리한다. (정리된 텍스트, 통계)를 반환한다."""
    lines = text.splitlines()
    paras = segment_paragraphs(lines)
    out_paras = []
    stats = {"paragraphs": len(paras), "junctions": 0, "space_joins": 0, "nospace_joins": 0}
    for para in paras:
        if len(para) == 1:
            glued = para[0]
        else:
            glued, insertions = kiwi.glue(para, return_space_insertions=True)
            stats["junctions"] += len(insertions)
            stats["space_joins"] += sum(1 for x in insertions if x)
            stats["nospace_joins"] += sum(1 for x in insertions if not x)
        # 원본 줄 안의 이중 공백(옛날 자간 맞추기 흔적)은 한 칸으로
        glued = _MULTI_SPACE.sub(" ", glued)
        out_paras.append(glued)
    cleaned = "\n\n".join(out_paras) + "\n"
    # Kiwi가 가끔 놓치는 마침표 뒤 공백만 따로 보정한다 (이 파일에서 4곳)
    cleaned, n_fixed = _PERIOD_NO_SPACE.subn(r"\1 \2", cleaned)
    stats["period_fixes"] = n_fixed
    return cleaned, stats


def process_file(path: Path, kiwi, args) -> None:
    data = path.read_bytes()
    enc = detect_encoding(data)
    text = data.decode(enc, errors="replace")
    cleaned, stats = clean_text(text, kiwi)

    out_dir = Path(args.out_dir) if args.out_dir else path.parent
    out_path = out_dir / f"{path.stem}-cleaned.txt"
    in_lines = text.count("\n") + 1
    out_lines = cleaned.count("\n")

    print(f"[{path.name}] 인코딩 {enc} / 문단 {stats['paragraphs']}개 / "
          f"줄 잇기 {stats['junctions']}곳 (띄움 {stats['space_joins']}, 붙임 {stats['nospace_joins']}) / "
          f"마침표 보정 {stats['period_fixes']}곳")
    print(f"  줄 수 {in_lines} -> {out_lines}, 용량 {len(data)} -> {len(cleaned.encode(args.out_encoding))} bytes")
    if args.dry_run:
        print(f"  (dry-run: {out_path} 쓰지 않음)")
        return

    out_dir.mkdir(parents=True, exist_ok=True)
    if not args.no_backup:
        backup = path.with_suffix(path.suffix + ".bak")
        if not backup.exists():
            shutil.copy2(path, backup)
            print(f"  백업: {backup.name}")
    out_path.write_text(cleaned, encoding=args.out_encoding)
    print(f"  저장: {out_path}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="한글 소설 TXT 하드 래핑 정리 (Kiwi glue 기반)")
    ap.add_argument("files", nargs="*", help="정리할 txt 파일 (여러 개 가능)")
    ap.add_argument("--dir", dest="directory", help="이 폴더 안의 *.txt를 전부 정리")
    ap.add_argument("--out-dir", help="정리본을 모을 폴더")
    ap.add_argument("--no-backup", action="store_true", help="원본 백업을 만들지 않음")
    ap.add_argument("--out-encoding", default="utf-8", choices=["utf-8", "cp949"],
                    help="출력 인코딩 (기본값: utf-8)")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 통계만 출력")
    args = ap.parse_args(argv)

    targets = [Path(f) for f in args.files]
    if args.directory:
        targets += sorted(Path(args.directory).glob("*.txt"))
    if not targets:
        ap.error("정리할 txt 파일을 지정해 주세요. 예: python kiwi_txt_cleaner.py 00.txt")

    try:
        from kiwipiepy import Kiwi
    except ImportError:
        print("Kiwi가 설치되어 있지 않습니다. 먼저 실행해 주세요:\n  pip install kiwipiepy", file=sys.stderr)
        return 1
    kiwi = Kiwi()

    for path in targets:
        if not path.is_file():
            print(f"건너뜀 (파일 없음): {path}", file=sys.stderr)
            continue
        process_file(path, kiwi, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

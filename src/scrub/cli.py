"""Command line: `scrub notes.txt`, or pipe text in."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

from .core import KINDS, redact


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scrub", description="Remove personal details from text.")
    parser.add_argument("file", nargs="?", help="text file to clean (reads standard input when left out)")
    parser.add_argument("--only", help=f"comma-separated kinds to remove (default: all of {', '.join(KINDS)})")
    parser.add_argument("--names", help="file with one known name per line, removed wherever it appears")
    parser.add_argument("--mask", action="store_true", help="keep the last few characters (**** **** **** 1111) instead of a label")
    parser.add_argument("--json", action="store_true", help="print the cleaned text and what was found as JSON")
    parser.add_argument("--check", action="store_true", help="print nothing; exit 1 if anything personal was found")
    parser.add_argument("--dir", help="folder of text files to clean; the cleaned copies go to --out")
    parser.add_argument("--out", help="where cleaned files go (a folder with --dir, a file with --column; default for --column is the screen)")
    parser.add_argument("--column", help="clean only this column of a CSV file and leave the others as they are")
    args = parser.parse_args(argv)

    if args.dir or args.column:
        return run_bulk(args)

    try:
        text = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
        names = [line.strip() for line in open(args.names, encoding="utf-8")] if args.names else None
        kinds = [kind.strip() for kind in args.only.split(",")] if args.only else None
        result = redact(text, kinds, names, mask=args.mask)
    except (OSError, ValueError) as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    if args.check:
        for kind, count in sorted(result.counts().items()):
            print(f"{count} {kind}", file=sys.stderr)
        return 1 if result.findings else 0
    if args.json:
        # The JSON never repeats what was removed: only where it was and what kind it was.
        found = [{"kind": f.kind, "start": f.start, "end": f.end} for f in result.findings]
        print(json.dumps({"text": result.text, "found": found, "counts": result.counts()}, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(result.text)
        summary = ", ".join(f"{count} {kind}" for kind, count in sorted(result.counts().items()))
        print(f"removed: {summary or 'nothing'}", file=sys.stderr)
    return 0


def run_bulk(args) -> int:
    """Folder and CSV modes: many pieces of text, one summary at the end."""
    if args.dir and (args.column or args.file):
        return fail("--dir cannot be combined with a file or --column")
    if args.column and not args.file:
        return fail("--column needs a CSV file to read")
    if args.json:
        return fail("--json works on one piece of text; use it without --dir or --column")
    if args.dir and not (args.out or args.check):
        return fail("--dir needs --out, the folder for the cleaned files")
    try:
        names = [line.strip() for line in open(args.names, encoding="utf-8")] if args.names else None
        kinds = [kind.strip() for kind in args.only.split(",")] if args.only else None
        clean = lambda text: redact(text, kinds, names, mask=args.mask)
        counts = Counter()
        if args.dir:
            clean_folder(Path(args.dir), Path(args.out) if args.out else None, clean, counts)
        else:
            clean_csv(args.file, args.column, args.out, args.check, clean, counts)
    except (OSError, ValueError, csv.Error) as problem:
        return fail(str(problem))

    if args.check:
        for kind, count in sorted(counts.items()):
            print(f"{count} {kind}", file=sys.stderr)
        return 1 if counts else 0
    summary = ", ".join(f"{count} {kind}" for kind, count in sorted(counts.items()))
    print(f"removed: {summary or 'nothing'}", file=sys.stderr)
    return 0


def fail(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 2


def clean_folder(source: Path, out: Path | None, clean, counts: Counter) -> None:
    if not source.is_dir():
        raise ValueError(f"{source} is not a folder")
    if out is not None and out.resolve() == source.resolve():
        raise ValueError("--out must be a different folder from --dir, so the originals are kept")
    for path in sorted(p for p in source.rglob("*") if p.is_file()):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            # Binary files are not text; say so rather than fail the whole folder.
            print(f"skipped {path}: not UTF-8 text", file=sys.stderr)
            continue
        result = clean(text)
        counts.update(result.counts())
        if out is not None:
            target = out / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(result.text, encoding="utf-8")


def clean_csv(path: str, column: str, out: str | None, check: bool, clean, counts: Counter) -> None:
    # newline="" lets the csv module keep line breaks inside quoted cells as they were.
    with open(path, encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    if not rows or column not in rows[0]:
        raise ValueError(f"column '{column}' not found in {path}")
    index = rows[0].index(column)
    for row in rows[1:]:
        if index < len(row):
            result = clean(row[index])
            counts.update(result.counts())
            row[index] = result.text
    if check:
        return
    if out:
        with open(out, "w", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerows(rows)
    else:
        csv.writer(sys.stdout, lineterminator="\n").writerows(rows)


if __name__ == "__main__":
    raise SystemExit(main())

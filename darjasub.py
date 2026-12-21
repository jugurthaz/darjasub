"""DarjaSub: local subtitle QA for SRT, WebVTT and multilingual bundles."""
from __future__ import annotations

import argparse
import html
import json
import math
import re
import sys
import unicodedata as ud
from dataclasses import asdict, dataclass
from pathlib import Path

VERSION = "0.1.0"
LIMIT = 8 * 1024 * 1024
TIMESTAMPS = {
    ".srt": re.compile(r"(\d{2,}):([0-5]\d):([0-5]\d),(\d{3})", re.ASCII),
    ".vtt": re.compile(r"(?:(\d{2,}):)?([0-5]\d):([0-5]\d)\.(\d{3})", re.ASCII),
}
MARKUP = re.compile(r"</?(?:b|i|u|c|ruby|rt|v|lang)(?=[.\s>])[^>]*>|<(?:\d{2,}:)?\d{2}:\d{2}\.\d{3}>", re.I)
SRT_MARKUP = re.compile(r"</?(?:b|i|u|s|font)(?=[\s>])[^>]*>", re.I)
ASS_STYLE = re.compile(r"\{\\an[1-9]\}")
STRONG = {"L", "R", "AL"}
RTL_LANGS = {"ar", "arb", "arq", "fa", "he", "ps", "ur", "yi"}


@dataclass(frozen=True)
class Finding:
    level: str
    code: str
    language: str
    line: int | None
    cue: str | None
    detail: str


@dataclass(frozen=True)
class Cue:
    ident: str | None
    line: int
    start: int
    end: int
    lines: tuple[str, ...]


def read_text(path: Path) -> str:
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("file exceeds 8 MiB")
    return raw.decode("utf-8-sig")


def to_ms(value: str, ext: str) -> int:
    match = TIMESTAMPS[ext].fullmatch(value)
    if not match or len(match.group(1) or "") > 9:
        raise ValueError("invalid timestamp")
    h, m, s, ms = match.groups()
    return ((int(h or 0) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def blocks(rows: list[str], start: int):
    block: list[str] = []
    base = start
    for idx in range(start, len(rows) + 1):
        if idx == len(rows) or not rows[idx].strip():
            if block:
                yield base + 1, block
                block = []
        else:
            if not block:
                base = idx
            block.append(rows[idx])


def parse(text: str, ext: str, lang: str) -> tuple[list[Cue], list[Finding]]:
    rows = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = 0
    cues: list[Cue] = []
    findings: list[Finding] = []
    if ext == ".vtt":
        if not re.fullmatch(r"WEBVTT(?:[ \t][^\n]*)?", rows[0]) or "-->" in rows[0]:
            return [], [Finding("error", "vtt-header", lang, 1, None, "Missing or invalid WEBVTT header.")]
        start = 1
        if start < len(rows) and rows[start].strip():
            findings.append(Finding("error", "vtt-header-gap", lang, start + 1, None, "Put a blank line after the WEBVTT header."))
    for line, block in blocks(rows, start):
        if ext == ".vtt" and (re.match(r"^NOTE(?:[ \t]|$)", block[0]) or (block[0] in {"STYLE", "REGION"} and (len(block) == 1 or "-->" not in block[1]))):
            continue
        ident = None if "-->" in block[0] else block[0].strip()
        t_index = int(ident is not None)
        if ext == ".srt" and not (ident and re.fullmatch(r"[0-9]+", ident)):
            findings.append(Finding("error", "srt-index", lang, line, ident, "An SRT cue must begin with a numeric index."))
        timing = block[t_index].strip() if t_index < len(block) else ""
        match = re.fullmatch(r"([^\s]+)[ \t]+-->[ \t]+([^\s]+)([ \t]+.*)?", timing)
        try:
            if not match or (ext == ".srt" and match.group(3)):
                raise ValueError("bad timing line")
            begin, end = (to_ms(stamp, ext) for stamp in match.groups()[:2])
        except ValueError:
            findings.append(Finding("error", "timing", lang, line + t_index, ident, "Invalid cue timing line."))
            continue
        clean = MARKUP if ext == ".vtt" else SRT_MARKUP
        payload = tuple(html.unescape(clean.sub("", row)) for row in block[t_index + 1:])
        if ext == ".srt":
            payload = tuple(ASS_STYLE.sub("", row) for row in payload)
        if any("-->" in raw for raw in block[t_index + 1:]):
            findings.append(Finding("error", "cue-gap", lang, line, ident, "A second timing arrow appears in the cue; check for a missing blank line."))
        cues.append(Cue(ident, line, begin, end, payload))
    if not cues:
        findings.append(Finding("error", "empty-track", lang, None, None, "No readable cues."))
    return cues, findings


def text_count(line: str) -> int:
    return sum(ud.category(char)[0] not in "CM" for char in line.strip())


def review(cues: list[Cue], lang: str, max_cps: float, rtl: bool, overlap: bool) -> list[Finding]:
    out: list[Finding] = []
    seen: set[str] = set()
    previous_start = -1
    furthest_end = -1
    for cue in cues:
        def note(level: str, code: str, detail: str):
            out.append(Finding(level, code, lang, cue.line, cue.ident, detail))
        if cue.ident is not None:
            if cue.ident in seen:
                note("warning", "duplicate-id", "Cue identifier is repeated.")
            seen.add(cue.ident)
        valid_range = cue.end > cue.start
        if cue.start < previous_start:
            note("warning", "out-of-order", "Cue starts before the previous cue.")
        elif valid_range and overlap and cue.start < furthest_end:
            note("warning", "overlap", f"Cue starts {furthest_end - cue.start} ms before an earlier cue ends.")
        previous_start = cue.start
        if valid_range:
            furthest_end = max(furthest_end, cue.end)
        count = sum(text_count(row) for row in cue.lines)
        if not count:
            note("warning", "empty-text", "No readable cue text.")
        if not valid_range:
            note("error", "duration", "Cue must end after it starts.")
        else:
            cps = count * 1000 / (cue.end - cue.start)
            if cps > max_cps:
                note("warning", "reading-speed", f"About {cps:.1f} characters/s; limit {max_cps:g}.")
        for offset, row in enumerate(cue.lines, start=1):
            classes = [ud.bidirectional(ch) for ch in row]
            strong = [cls for cls in classes if cls in STRONG]
            has_arabic_or_hebrew = any(cls in {"R", "AL"} and ud.category(char).startswith("L") for char, cls in zip(row, classes))
            if rtl and has_arabic_or_hebrew and strong and strong[0] == "L":
                note("warning", "rtl-leading-latin", f"Text line {offset} starts in a left-to-right direction. Check the reading order and punctuation in your player.")
            if any(cls in {"LRO", "RLO"} for cls in classes):
                note("warning", "bidi-override", f"Text line {offset} contains a direction override. Check that it is intentional.")
    return out


def tagged_files(values: list[str]) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    for value in values:
        tag, delim, file = value.partition("=")
        if not delim or not file or not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", tag):
            raise ValueError("each track must look like arq=subtitles.vtt")
        lang = tag.lower()
        if lang in paths:
            raise ValueError(f"track repeated: {lang}")
        paths[lang] = Path(file)
    return paths


def manifest(path: Path | None) -> dict[str, tuple[str, ...]]:
    if path is None:
        return {}
    raw = json.loads(read_text(path))
    if not isinstance(raw, dict) or set(raw) != {"required_tracks", "expected_ids"}:
        raise ValueError("manifest must have required_tracks and expected_ids")
    languages, ids = raw["required_tracks"], raw["expected_ids"]
    if not isinstance(languages, list) or not languages or not all(isinstance(item, str) and re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", item) for item in languages):
        raise ValueError("required_tracks must be a nonempty list of language tags")
    if not isinstance(ids, list) or not all(isinstance(item, str) and item and item.strip() == item and not any(ud.category(ch)[0] == "C" for ch in item) for item in ids):
        raise ValueError("expected_ids must be a list of nonempty cue identifiers or an empty list")
    if len(set(ids)) != len(ids) or len({item.lower() for item in languages}) != len(languages):
        raise ValueError("manifest contains duplicate track tags or cue identifiers")
    return {item.lower(): tuple(ids) for item in languages}


def check(args) -> tuple[dict[str, int], list[Finding]]:
    paths = tagged_files(args.track)
    required = manifest(args.manifest)
    counts: dict[str, int] = {}
    result: list[Finding] = []
    for lang in required:
        if lang not in paths:
            result.append(Finding("error", "missing-track", lang, None, None, "Required track not supplied."))
    for lang, path in paths.items():
        ext = path.suffix.lower()
        try:
            if ext not in TIMESTAMPS:
                raise ValueError("choose an .srt or .vtt file")
            cues, findings = parse(read_text(path), ext, lang)
        except (OSError, ValueError) as exc:
            result.append(Finding("error", "input", lang, None, None, str(exc)))
            continue
        counts[lang] = len(cues)
        result.extend(findings)
        rtl = lang.split("-")[0] in RTL_LANGS
        result.extend(review(cues, lang, args.max_cps, rtl, not args.allow_overlap))
        expected = required.get(lang, ())
        if ext == ".srt" and any(not (item.isascii() and item.isdecimal()) for item in expected):
            result.append(Finding("error", "id-format", lang, None, None, "Named segment IDs require WebVTT; SRT supports numeric IDs only."))
            continue
        expected_set = set(expected)
        observed: dict[str, int] = {}
        for cue in cues:
            if cue.ident is not None and cue.ident in expected_set:
                observed.setdefault(cue.ident, cue.line)
        for ident in expected:
            if ident not in observed:
                result.append(Finding("error", "missing-id", lang, None, ident, "Expected cue ID is missing."))
        ordinals = [observed[ident] for ident in expected if ident in observed]
        if ordinals != sorted(ordinals):
            result.append(Finding("warning", "segment-order", lang, None, None, "Expected cue IDs are out of manifest order."))
    return counts, result


def visible(value: str) -> str:
    """Keep input-supplied control characters out of the terminal report."""
    return "".join(f"\\u{ord(ch):04x}" if ud.category(ch)[0] == "C" else ch for ch in value)


def main(argv=None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--version", action="version", version=f"DarjaSub {VERSION}")
    cli.add_argument("--track", action="append", required=True, metavar="LANG=FILE", help="Subtitle track. Repeat for each language.")
    cli.add_argument("--manifest", type=Path, help="JSON with required_tracks and expected_ids.")
    cli.add_argument("--max-cps", type=float, default=20.0, help="Reading speed warning threshold (default: 20, configurable).")
    cli.add_argument("--allow-overlap", action="store_true", help="Do not flag overlapping cues.")
    cli.add_argument("--strict", action="store_true", help="Return exit status 1 if warnings are present.")
    cli.add_argument("--format", choices=("text", "json"), default="text")
    args = cli.parse_args(argv)
    if not math.isfinite(args.max_cps) or args.max_cps <= 0:
        cli.error("--max-cps must be a positive finite number")
    try:
        counts, findings = check(args)
    except (OSError, ValueError) as exc:
        cli.error(visible(str(exc)))
    errors = sum(item.level == "error" for item in findings)
    warnings = len(findings) - errors
    if args.format == "json":
        print(json.dumps({"version": VERSION, "tracks": counts, "errors": errors, "warnings": warnings, "findings": list(map(asdict, findings))}, ensure_ascii=True, indent=2))
    else:
        for item in findings:
            line = f":{item.line}" if item.line is not None else ""
            ident = f" ({item.cue})" if item.cue is not None else ""
            print(visible(f"{item.language}{line}{ident} [{item.level}:{item.code}] {item.detail}"))
        print(f"DarjaSub: {len(counts)} track(s) checked, {sum(counts.values())} cue(s), {errors} error(s), {warnings} warning(s).")
    return 2 if errors else 1 if args.strict and warnings else 0


if __name__ == "__main__":
    sys.exit(main())

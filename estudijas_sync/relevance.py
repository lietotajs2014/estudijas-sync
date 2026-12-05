"""Vai informācija attiecas uz tevi — studiju programmu/plūsmu (piem. RMCE0) un grupu (piem. 3).

Vienā Moodle kursā bieži ir vairāku programmu un grupu uzdevumi. Teksts, faila,
uzdevuma vai sadaļas nosaukums tiek novērtēts šādi:
  - minēta tava programma (RMCE0, RMCE0-3, RMCE03 ...) → tev, ja vien nav norādīta cita grupa;
  - minētas tikai citas programmas (RMMB0, RDBM0 ...) → citiem;
  - minētas grupas ("1. un 2. grupa", "3.gr.", "grupa 3", "1.–3. grupa") → tev, ja tava ir starp tām;
  - nekas no tā → vispārīgs (paturam).
"""
from __future__ import annotations

import re
from collections import Counter

MINE, OTHER = "tev", "citai grupai/programmai"

_GROUP_BEFORE = re.compile(
    r"((?:(?<![\d.])\d{1,2}\.?\s*(?:,|un|–|-|/|&)\s*)*(?<![\d.])\d{1,2})\.?\s*(?:grup\w*|gr\b\.?)", re.I)
_GROUP_AFTER = re.compile(r"\b(?:grup\w*|gr\.)\s*:?\s*(?:nr\.?\s*)?(\d{1,2}(?:\s*(?:,|un|&)\s*\d{1,2}(?![\d.]\d))*)(?![\d.,]\d)(?!\d)", re.I)
# "RICL0 1-1,2" / "RMCE0 1-3" = kurss 1, grupa(s) ... (uzreiz aiz programmas koda)
_COURSE_GROUPS = re.compile(r"^\s*\d\s?-\s?(\d{1,2}(?:\s*,\s*\d{1,2})*)(?![\d.])")
# "kurss: 1", "1. kurss", "RMCE0 1-3" (kurss 1, grupa 3)
_YEAR = re.compile(r"\bkurs\w*\s*:?\s*(\d)(?!\d)|(?<!\d)(\d)\.?\s*kurs", re.I)
_RANGE = re.compile(r"(\d{1,2})\.?\s*[–-]\s*(\d{1,2})")


def group_numbers(text: str) -> set[int]:
    out: set[int] = set()
    for m in _GROUP_BEFORE.finditer(text or ""):
        chunk = m.group(1)
        for a, b in _RANGE.findall(chunk):
            a, b = int(a), int(b)
            if 0 < b - a < 15:
                out.update(range(a, b + 1))
        out.update(int(x) for x in re.findall(r"\d{1,2}", chunk))
    for m in _GROUP_AFTER.finditer(text or ""):
        out.update(int(x) for x in re.findall(r"\d{1,2}", m.group(1)))
    return {g for g in out if 0 < g < 50}


def year_numbers(text: str) -> set[int]:
    out = {int(a or b) for a, b in _YEAR.findall(text or "")}
    m = _COURSE_GROUPS.match(text or "")
    if m:
        out.add(int(text.strip()[0]))
    return {y for y in out if 1 <= y <= 6}


# RTU programmu/plūsmu kodi: burts + 3 burti + cipars (RMCE0, RDBM0, ...), neobligāti ar grupu: RMCE0-3, RMCE03
PROGRAM_RX = re.compile(r"(?<![^\W\d_])([A-ZĀ-Ž][A-ZĀ-Ž]{3}\d)(?:\s?[-/]\s?(\d{1,2})(?![\d.]\d)|(\d{1,2})(?![\d.]\d))?(?![^\W\d_])")


def detect_identity(names: list[str]) -> dict:
    """No Moodle grupu (un kursu) nosaukumiem uzmin programmu, kursu (studiju gadu) un grupu.

    Piem. ["RMCE0 - kurss: 1; grupa: 3", "Visi"] → {"program": "RMCE0", "year": "1", "group": "3"}.
    """
    programs: Counter[str] = Counter()
    groups_by_prog: Counter[tuple[str, int]] = Counter()
    loose_groups: Counter[int] = Counter()
    years: Counter[int] = Counter()
    for name in names:
        name = name or ""
        for m in PROGRAM_RX.finditer(name.upper()):
            code, g1, g2 = m.groups()
            programs[code] += 1
            if g1 or g2:
                groups_by_prog[(code, int(g1 or g2))] += 1
            cg = _COURSE_GROUPS.match(name[m.end():])   # "RMCE0 1-3"
            if cg and not (g1 or g2):
                groups_by_prog[(code, int(cg.group(1).split(",")[0]))] += 1
        for g in group_numbers(name):
            loose_groups[g] += 1
        for y in year_numbers(name):
            years[y] += 1
        for m in PROGRAM_RX.finditer(name.upper()):
            for y in year_numbers(name[m.end():][:6]):
                years[y] += 1
    program = programs.most_common(1)[0][0] if programs else ""
    group = ""
    with_prog = [(g, n) for (p, g), n in groups_by_prog.items() if p == program]
    if with_prog:
        group = str(max(with_prog, key=lambda x: x[1])[0])
    elif loose_groups:
        group = str(loose_groups.most_common(1)[0][0])
    return {"program": program, "group": group, "year": str(years.most_common(1)[0][0]) if years else "",
            "program_candidates": [p for p, _ in programs.most_common(5)],
            "group_candidates": sorted({str(g) for (_, g) in groups_by_prog} | {str(g) for g in loose_groups},
                                       key=int)}


def _code_regex(program: str, override: str | None) -> re.Pattern | None:
    """Regex, kas atrod jebkuru tādas pašas formas programmas kodu (RMCE0 → R + 3 burti + cipars),
    ar neobligātu grupas numuru: RMCE0-3, RMCE0/3, RMCE03."""
    if override:
        core = override
    else:
        m = re.fullmatch(r"([A-ZĀ-Ž])([A-ZĀ-Ž]+)(\d)", program or "")
        if not m:
            return None
        letters = rf"{m.group(1)}[A-ZĀ-Ž]{{{len(m.group(2))}}}"
        # bieži raksta burtu O cipara 0 vietā (RICLO 1-1,2) — der tikai, ja aiz tā seko "<kurss>-<grupa>"
        core = rf"{letters}\d|{letters}O(?=\s\d\s?-\s?\d)"
    return re.compile(rf"(?<![^\W\d_])({core})(?:\s?[-/]\s?(\d{{1,2}})(?![\d.]\d)|(\d{{1,2}})(?![\d.]\d))?(?![^\W\d_])")


def _norm(code: str) -> str:
    return code[:-1] + "0" if code.endswith("O") else code


class Matcher:
    def __init__(self, program: str = "", groups: set[int] | None = None, other_pattern: str | None = None,
                 year: int | None = None):
        self.program = (program or "").strip().upper()
        self.groups = set(groups or ())
        self.year = year
        self.code_rx = _code_regex(self.program, other_pattern)

    @property
    def active(self) -> bool:
        return bool(self.program or self.groups)

    @classmethod
    def build(cls, program: str, group: str, extra_groups: list[str], moodle_groups: list[str],
              other_pattern: str | None = None, year: str = "") -> "Matcher":
        program = (program or "").strip().upper()
        groups: set[int] = set()
        for g in [group, *extra_groups]:
            g = str(g or "").strip()
            if g.isdigit():
                groups.add(int(g))
            elif g:
                groups |= group_numbers(g)
        tmp = cls(program, set(), other_pattern)
        for name in moodle_groups:  # Moodle grupas, kurās tu esi (piem. "RMCE0 3. grupa")
            groups |= group_numbers(name)
            if tmp.code_rx:
                for code, g1, g2 in tmp.code_rx.findall(name):
                    if code == program and (g1 or g2):
                        groups.add(int(g1 or g2))
        y = str(year or "").strip()
        return cls(program, groups, other_pattern, int(y) if y.isdigit() else None)

    def evaluate(self, text: str) -> str | None:
        if not text or not self.active:
            return None
        mine_code = False
        other_codes = False
        groups = group_numbers(text)
        if self.program:
            if self.code_rx:
                hits = list(self.code_rx.finditer(text))
                mine_groups: set[int] = set()
                mine_years: set[int] = set()
                for i, h in enumerate(hits):
                    code, g1, g2 = _norm(h.group(1)), h.group(2), h.group(3)
                    if code != self.program:
                        other_codes = True
                        continue
                    mine_code = True
                    if g1 or g2:
                        mine_groups.add(int(g1 or g2))
                    # grupas, kas attiecas tieši uz tavu kodu: teksts līdz nākamajam kodam
                    seg = text[h.end():hits[i + 1].start() if i + 1 < len(hits) else len(text)]
                    cg = _COURSE_GROUPS.match(seg)
                    if cg:
                        mine_groups.update(int(x) for x in re.findall(r"\d{1,2}", cg.group(1)))
                    mine_groups |= group_numbers(seg)
                    mine_years |= year_numbers(seg)
                if mine_code and len(hits) > 1:
                    groups = mine_groups        # vairākas programmas — tikai tavai piederošās grupas
                elif mine_code:
                    groups |= mine_groups
            elif self.program.lower() in text.lower():
                mine_code = True
        if mine_code and self.year and mine_years and self.year not in mine_years:
            return OTHER   # tava programma, bet cits kurss (studiju gads)
        if mine_code:
            if groups and self.groups and not (groups & self.groups):
                return OTHER
            return MINE
        if other_codes:
            return OTHER
        if groups and self.groups:
            return MINE if groups & self.groups else OTHER
        return None

    def first(self, *texts: str) -> str | None:
        """Pirmais nenulles vērtējums (no specifiskākā uz vispārīgāko)."""
        for t in texts:
            r = self.evaluate(t)
            if r:
                return r
        return None

"""Local gate: the residue scans pass on the z-sdlc release this plugin supports.

0.7.0 requires z-sdlc 3.0.0, but the upstream coverage gate in test_transform_rules_lint.py
reads a v2.2.0 checkout, so nothing ran the post-file-write residue scans over 3.0.0's own
text. Sleeved's migration to 3.0.0 then halted (2026-11-26) on six lines contract 0026 added
or extended: they decide whether a knowledge or discipline file is on disk because the adapter
took it, and neither a rewrite rule nor a Check 2 exemption row covered them.

This gate exports the supported release's skills, process docs, templates and agents with
`git archive` (never a checkout of the shared clone). It checks that every knowledge-layer path
and `provenance_log` mention there has a rewrite rule or an exemption row, pins the exempt lines'
text, and flags any other line that looks like a file-presence rule. That last check is a keyword
tripwire (`_LOOKS_LIKE_PRESENCE`): a line worded outside its keywords passes, so read the release's
contract-change entries too. It doesn't scan `CLAUDE-SDLC.md`, `playbooks/` or `bundles/` yet.

CI never runs it: it needs ~/Projects/cc-sdlc with the release tag. Run it before releasing the
plugin or bumping `supported_zsdlc_version`, with REQUIRE_ZSDLC_TAG=1 so a missing tag fails
instead of skipping.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
from collections.abc import Iterable, Iterator
from pathlib import Path

import pytest

import test_transform_rules_lint as lint

_ROOT = Path(__file__).resolve().parent.parent
_UPSTREAM = Path.home() / "Projects" / "cc-sdlc"
_TAG = "v" + json.loads((_ROOT / "adapter.json").read_text())["supported_zsdlc_version"]

# Contract 0026's file-presence lines: upstream path, opening words, and the first 16 hex digits
# of the sha256 of the whole line at the supported tag. They are the closed list post-operation
# Check 2 exempts; each must start exactly one line upstream. Row 6 exempts the WHOLE line, so the
# hash pins the text it was reviewed at: when upstream changes a line (or the plugin moves to a new
# release), re-read it, check it still only tests what is on disk and doesn't tell an agent to read
# or write a knowledge file or the provenance log, then update the hash here.
FILE_PRESENCE = [
    ("skills/sdlc-migrate/SKILL.md", "**The knowledge layer is the adapter's** when", "ab2e65853bd8f547"),
    ("skills/sdlc-migrate/SKILL.md", "- **Every other file there**", "db31ba90800212f9"),
    ("skills/sdlc-migrate/SKILL.md", "- **In a full migration** (no `source_version`)", "b3a80e3fd33f2b1a"),
    (
        "skills/sdlc-migrate/SKILL.md",
        "When the knowledge layer is the adapter's (Pre-Flight Check, Step 2, The knowledge layer is the"
        " adapter's), skip the discipline files the adapter took.",
        "dc683191995b1af2",
    ),
    ("skills/sdlc-migrate/SKILL.md", "> - Dimension 7 (Migration Integrity):", "d71082a21a5985c7"),
    ("agents/sdlc-compliance-auditor.md", "7. **Migration integrity**", "8c597222a9e41781"),
    ("skills/sdlc-audit/references/compliance-methodology.md", "- **7b. File completeness:**", "c03a27c2cd083531"),
    ("process/adapter-lifecycle-protocol.md", "**The knowledge layer is the adapter's** when", "5f7482086b25da3f"),
]

# A line that something rewrites or flags (a knowledge-layer path, the provenance log, or a Pass 2
# concept term) AND says a file is the adapter's, off disk or not missing looks like a file-presence
# rule. The path classifier puts such a line in an ordinary rewrite family, so without this check a
# new one would pass the gate unseen. It is a keyword list, not a proof (see the module docstring).
_LOOKS_LIKE_PRESENCE = re.compile(
    r"is the adapter's|the adapter took|files it took|aren't missing|not missing|belongs to the adapter"
    r"|no `installed_files` entry|no copy on disk|off disk|absent from disk|isn't on disk"
)
_CHECK2_PATH = re.compile(r"(\[sdlc-root\]|ops/sdlc)/(knowledge|disciplines)/")
_PASS2_TERMS = re.compile(
    r"\bknowledge stores?\b|\bknowledge files?\b|\bdiscipline files?\b|\bparking[- ]lot entr|\bknowledge-store entr"
    r"|\bdiscipline parking[- ]lots?\b|\bknowledge YAMLs?\b|\bYAML knowledge files?\b|\bagent-context-map\b",
    re.IGNORECASE,
)
_RESIDUE = re.compile(_CHECK2_PATH.pattern + r"|provenance_log|" + _PASS2_TERMS.pattern, re.IGNORECASE)
# z-sdlc runs sdlc-initialize from its source and never installs it, so no project carries its text.
_NOT_INSTALLED = ("skills/sdlc-initialize/",)
# Lines that look like one but that the rules rewrite, reviewed, with the same hash pin. A line with a
# path must still land in a family whose rule row exists.
_MIGRATE_ADAPTER_34 = (("**Adapter delegation:** Under §3.3's condition (the adapter declares a `knowledge-update` phase and"
                        " the project has no `agent-context-map.yaml`)"), "3f80a7bcc852cf39")
REVIEWED_REWRITES = [
    # Impact-analysis rows: reads of the parking lots and project knowledge, with "(Not for a file the
    # adapter took.)" added.
    ("skills/sdlc-migrate/SKILL.md", "| Discipline parking lots |", "a4a4642776b7ac34"),
    ("skills/sdlc-migrate/SKILL.md", "| Project knowledge |", "8be218e8e98ea06a"),
    # z-sdlc 4.0.1: §3.4's steps 4 and 5, the same reads with "(none the adapter took)" added: their exact rows take the
    # new text and drop the parenthetical, and §3.4's adapter line is rewritten to say the steps search memory.
    ("skills/sdlc-migrate/SKILL.md", _MIGRATE_ADAPTER_34[0], _MIGRATE_ADAPTER_34[1]),
    ("skills/sdlc-migrate/SKILL.md", "- Read each `[sdlc-root]/disciplines/*.md` parking lot (none the adapter took)",
     "a041c192564cdd21"),
    ("skills/sdlc-migrate/SKILL.md",
     ("- Read each `[sdlc-root]/knowledge/**/*.yaml` that the project has customized (none the adapter took)"),
     "421604007293a5f9"),
    # Drift detection's scope, older than contract 0026: earlier migrations have always rewritten its
    # "knowledge YAMLs", and it isn't one of the lines contract 0026 depends on.
    ("skills/sdlc-migrate/SKILL.md", "**Runs in Phase 1** (§1.2a), before the point of no return", "3c26d5d76408b533"),
]
_INSTALLED = {"skills/": ".claude/skills/", "agents/": ".claude/agents/", "process/": "ops/sdlc/process/",
              "templates/": "ops/sdlc/templates/"}


def _installed(rel: str) -> str:
    top = next(t for t in _INSTALLED if rel.startswith(t))
    path = _INSTALLED[top] + rel[len(top):]
    # The plugin's docs name the migrate skill by its folder: the literal `sdlc-migrate/SKILL.md`
    # is reserved for the override the plugin no longer ships (test_transform_rules_lint).
    return path.removesuffix("SKILL.md") if rel == "skills/sdlc-migrate/SKILL.md" else path


def _has_tag() -> bool:
    try:
        return subprocess.run(
            ["git", "-C", str(_UPSTREAM), "rev-parse", "--verify", "--quiet", f"{_TAG}^{{commit}}"],
            capture_output=True, timeout=10,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


if os.environ.get("REQUIRE_ZSDLC_TAG") == "1" and not _has_tag():
    raise RuntimeError(f"REQUIRE_ZSDLC_TAG=1, but ~/Projects/cc-sdlc has no {_TAG} tag")
pytestmark = pytest.mark.skipif(not _has_tag(), reason=f"needs ~/Projects/cc-sdlc with the {_TAG} tag")


@pytest.fixture(scope="module")
def release(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    out = tmp_path_factory.mktemp("zsdlc")
    tar = subprocess.run(
        ["git", "-C", str(_UPSTREAM), "archive", _TAG, "skills", "process", "templates", "agents", "playbooks", "CLAUDE-SDLC.md",
         "skeleton/manifest.json"],
        capture_output=True, check=True, timeout=60,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(out, filter="data")
    saved = lint._UPSTREAM
    lint._UPSTREAM = out  # the coverage helpers read this module global
    try:
        yield out
    finally:
        lint._UPSTREAM = saved


def _sha(line: str) -> str:
    return hashlib.sha256(line.encode()).hexdigest()[:16]


def _presence_line(release: Path, rel: str, opening: str) -> tuple[int, str]:
    lines = (release / rel).read_text().split("\n")
    hits = [(n, ln) for n, ln in enumerate(lines, start=1) if ln.strip().startswith(opening)]
    assert len(hits) == 1, f"{rel}: {len(hits)} lines start {opening!r}; revisit Check 2's file-presence row"
    return hits[0]


def _is_presence_line(release: Path, rel: str, n: int) -> bool:
    return any(rel == r and _presence_line(release, r, o)[0] == n for r, o, _h in FILE_PRESENCE)


def _audit() -> str:
    return (_ROOT / "references" / "post-operation-audit.md").read_text()


def _check2_rows() -> list[str]:
    check2 = _audit().split("### Check 2 ", 1)[1].split("\n### Check 2a", 1)[0]
    return [ln for ln in check2.splitlines() if re.match(r"\| \d+ \|", ln)]


def _presence_row() -> str:
    rows = [r for r in _check2_rows() if "contract 0026" in r.lower()]
    assert len(rows) == 1, "Check 2's table needs exactly one row for contract 0026's file-presence lines"
    return rows[0]


class TestContract0026FilePresenceLines:
    def test_each_line_is_still_upstream_unchanged_and_still_trips_a_residue_scan(self, release: Path) -> None:
        for rel, opening, sha in FILE_PRESENCE:
            _n, line = _presence_line(release, rel, opening)
            assert _RESIDUE.search(line), (rel, opening)  # a path, the provenance log or a Pass 2 term
            assert _sha(line) == sha, (
                f"{rel} line {opening!r} changed upstream ({_sha(line)}): re-review it before exempting it again"
            )

    def test_every_line_that_looks_like_one_is_listed_or_reviewed(self, release: Path) -> None:
        rules = lint._rules()
        exempt_files = tuple(f for f in lint._EXEMPT_FILES)
        unreviewed = []
        for f in sorted(release.rglob("*.md")):
            rel = str(f.relative_to(release))
            if rel.startswith(_NOT_INSTALLED):
                continue
            for n, line in enumerate(f.read_text().split("\n"), start=1):
                if not (_RESIDUE.search(line) and _LOOKS_LIKE_PRESENCE.search(line)):
                    continue
                if _is_presence_line(release, rel, n):
                    continue
                if rel == _MIGRATE and any(line.strip().startswith(o) for o, _h in MAP_LINES_KEPT):
                    continue  # Check 6 step 4 keeps it verbatim and TestAgentContextMapLines pins its text
                if rel.startswith(lint._BARE_EXEMPT_FILES):
                    continue  # row 4: the changelog and its archive are exempt from every scan
                if rel.startswith(exempt_files) and "provenance_log" not in line:
                    continue  # row 3: the process docs are exempt from the path scan
                reviewed = next((h for r, o, h in REVIEWED_REWRITES if r == rel and line.strip().startswith(o)), None)
                if reviewed is not None:
                    assert _sha(line) == reviewed, f"{rel}:{n} changed upstream ({_sha(line)}): re-review it"
                    if _CHECK2_PATH.search(line):
                        fams = {fam for rr, nn, fam, _ in lint._upstream_occurrences() if rr == rel and nn == n}
                        assert fams and all(lint._FAMILY_MARKERS.get(fam, "\0") in rules for fam in fams), (rel, n, fams)
                    continue
                unreviewed.append(f"{rel}:{n}: {line.strip()[:120]}")
        assert not unreviewed, f"lines that look like contract 0026 file-presence rules, neither listed nor reviewed: {unreviewed}"

    def test_check_2_exempts_exactly_these_lines_by_installed_file_and_opening_words(self) -> None:
        row = _presence_row()
        for rel, opening, _sha_pin in FILE_PRESENCE:
            assert f"`{_installed(rel)}`" in row, _installed(rel)
            assert opening in row, opening
        # Only these lines, one "starting" span each, so the row can't gain a line the gate doesn't pin.
        assert row.count(" starting `") == len(FILE_PRESENCE), row.count(" starting `")
        assert "any other line in these files is checked as usual" in row
        # At run time row 6 matches by opening words alone, so a read added upstream must void it.
        assert "it is not exempt but a **REGRESSION**" in row
        # A backslash inside a code span is literal in Markdown: an agent would look for it.
        assert "\\`" not in row

    def test_the_provenance_scan_exempts_them_too(self) -> None:
        m = re.match(r"\| (\d+) \|", _presence_row())
        assert m
        row_no = m.group(1)
        prov = _audit().split("**Second scan: the on-disk provenance log.**", 1)[1].split("**Action on hit:**", 1)[0]
        assert f"row {row_no}" in prov, f"the provenance scan must exempt Check 2 row {row_no}"

    def test_the_contract_residue_audit_uses_the_same_row(self) -> None:
        cma = (_ROOT / "references" / "content-merge-audits.md").read_text()
        listed = cma.split("exactly the rows of the table in `post-operation-audit.md` Check 2", 1)[1].split(")", 1)[0]
        assert "contract 0026's file-presence lines" in listed
        # The transformer's own Audit 5 summary named fenced demos as the only exemption and halted on these.
        agent = (_ROOT / "agents" / "neuroloom-transformer.md").read_text()
        audit5 = agent.split("### Audit 5: Contract Residue", 1)[1].split("\n### ", 1)[0]
        assert "contract 0026's file-presence lines (row 6) are exempt line by line" in audit5

    def test_the_transformer_keeps_them_verbatim(self) -> None:
        agent = " ".join((_ROOT / "agents" / "neuroloom-transformer.md").read_text().split())
        # Pass 1's exclusion zones, Pass 2's prose regions and the Constraints all name the row, and no
        # warning is raised for these lines (Audit 6 halts on an unresolved one).
        assert "Contract 0026's file-presence lines, the closed list in `post-operation-audit.md` Check 2 row 6" in agent
        assert "and contract 0026's file-presence lines, `post-operation-audit.md` Check 2 row 6," in agent
        assert "Never transform contract 0026's file-presence lines" in agent
        # Pass 2 keeps them, so Audit 7 must not warn on the concept terms they carry.
        audit7 = agent.split("### Audit 7: Concept-Terminology Residue", 1)[1].split("### ", 1)[0]
        assert "Contract 0026's file-presence lines (`post-operation-audit.md` Check 2 row 6)" in audit7
        assert agent.count("emit no `transformation_warning` for them") >= 2
        assert "every mention of the file is rewritten (§ \"Provenance records\" in `pattern-mapping-rules.md`) except on the changelog's lines and the lines in the next bullet" in agent
        rules = (_ROOT / "references" / "pattern-mapping-rules.md").read_text()
        assert "**Contract 0026's file-presence lines are exempt from Pass 1 and Pass 2 — HARD EXCLUSION:**" in rules
        hard = rules.split("**Contract 0026's file-presence lines are exempt from Pass 1 and Pass 2", 1)[1].split("\n**", 1)[0]
        assert "`post-operation-audit.md` Check 2" in hard  # the one list; no second copy here


# The factory's access-control lines: they name the discipline and knowledge files a factory agent may commit, which
# the project's CODEOWNERS leaves without an owner and implement_guard.py's check_commits then lets through (it refuses
# the factory's own files and GOVERNING_KNOWLEDGE), plus the two lines that act on that grant in words a row rewrites
# (sdlc-revise's hygiene paragraph, sdlc-audit's `hygiene` route). Post-operation Check 2 row 8 keeps them; (upstream
# path, opening words, sha16 of the whole item at the supported tag). An item runs from its opening line through every
# following line indented deeper than it, so factory.md's wrapped CODEOWNERS items are pinned with their continuation
# and nested lines.
FACTORY_ACCESS = [
    ("skills/sdlc-implement/SKILL.md", "- **Off-limits paths:**", "a81f9b279ddfdda7"),
    ("skills/sdlc-revise/SKILL.md", "- **Off-limits paths:**", "a81f9b279ddfdda7"),
    ("skills/sdlc-reproduce/SKILL.md", "- **Off-limits paths:**", "a81f9b279ddfdda7"),
    ("skills/sdlc-revise/SKILL.md", "SDLC hygiene is part of the work:", "a23aa7363a8ac321"),
    ("process/factory.md", "- CODEOWNERS on", "6d7f93b6f406eb79"),
    ("process/factory.md", "- **Off-limits paths:**", "a81f9b279ddfdda7"),
    ("process/factory.md", "- **Owner-less lines, after the owned ones,**", "c970aa9af1ef01eb"),
    ("process/factory.md", "- **Then owned again, after the owner-less lines**", "4d030a3cf0a7e55c"),
    ("process/factory.md", "- **The other knowledge YAMLs are agent-writable on purpose**", "9de3596be6b0f73f"),
    # 0.8.4: D3 rule 4 (z-sdlc 4.1.0) says an adapter's memory store holds the knowledge in place of ops/sdlc/knowledge/,
    # beside the services list CODEOWNERS owns: true as written in a Neuroloom project.
    ("process/factory.md", "4. **Services come from a reviewed list.**", "8a48f585d8e18d2a"),
    ("process/factory-runbook.md", "| E2 |", "5813b9695f452ea7"),
    ("skills/sdlc-audit/SKILL.md", "- `hygiene`: SDLC hygiene an agent may write", "e793ecd02d8a9663"),
]
# The other instructions that act on the grant, in words no scan or row matches, so they stay as upstream has them
# without a place on row 8.
UNTOUCHED_HYGIENE = [
    ("skills/sdlc-implement/SKILL.md", "**Fix what the issue names, and finish small related fixes here.**"),
    ("skills/sdlc-execute/SKILL.md", "**Add-ons and follow-ups.**"),
]


def _concept_row_phrases() -> list[str]:
    """The literal z-sdlc phrases the concept-term rows of pattern-mapping-rules.md match: each row's first cell, from
    the concept-terminology table through the heading-label table, before its parenthetical, without placeholders."""
    rules = lint._rules()
    start, end = "**Knowledge-layer concept terminology", "**Label-prefix-before-parenthetical"
    assert start in rules and end in rules, f"pattern-mapping-rules.md lost a heading the phrase list is cut by: {start!r} or {end!r}"
    body = rules.split(start, 1)[1].split(end, 1)[0]
    phrases = set()
    for ln in body.splitlines():
        if ln.startswith("| `"):
            cell = ln.split(" | ", 1)[0].split(" (", 1)[0]
            phrases |= {p for p in re.findall(r"`([^`]+)`", cell) if not re.search(r"[<\[]|\bN\b", p)}
    # A phrase with no word in it (punctuation from a malformed row) would match nearly every line.
    return sorted((p for p in phrases if re.search(r"[A-Za-z]{3}", p)), key=len, reverse=True)


# What a residue scan's pattern or a concept-term row's phrase matches: Check 2's path scan, the terms of Check 2b,
# Audit 5, Audit 7 and Pass 2's residue scan, the map's name in any case (Check 6 step 4), the provenance log, Check
# 2d's links, an unprefixed knowledge-layer path, the communication protocol's name (the port's named-YAML check), and
# every concept-term row's phrase. Path rows all name a `[sdlc-root]/` path, which the first pattern covers.
_ANY_SCAN = re.compile(
    "|".join([
        _RESIDUE.pattern, r"\bknowledge index\b|\bknowledge store gaps?\b|\bknowledge area\b",
        r"\]\((\./|\.\./)*(knowledge|disciplines|bundles)/", r"(?<![\w\]/.-])(knowledge|disciplines)/",
        r"\bagent-communication-protocol\b", *(r"(?<!\w)" + re.escape(p) + r"(?!\w)" for p in _concept_row_phrases()),
    ]),
    re.IGNORECASE,
)
# A line that hits _ANY_SCAN and says who may write what looks like an access-control line wherever it is, as the
# `hygiene` route in sdlc-audit, a core skill, does. A keyword tripwire, like _LOOKS_LIKE_PRESENCE.
_GRANT_VERBS = ("write", "edit", "commit", "change", "correct", "update", "modify", "touch", "append", "add")
_LOOKS_LIKE_GRANT = re.compile(
    r"(?i)CODEOWNERS|implement_guard|publish guard|write guard|owner-less|agent-writable|off-limits"
    r"|\b(?:an? agent|the agent|agents|you|it|they|a stage|this stage|the stage) (?:may|can) (?:" + "|".join(_GRANT_VERBS) + r")\b"
)


def _grant_lines_outside_row_8(release: Path, lines: Iterable[tuple[str, int, str]]) -> list[str]:
    return [f"{rel}:{n}: {line.strip()[:100]}" for rel, n, line in lines
            if _ANY_SCAN.search(line) and _LOOKS_LIKE_GRANT.search(line) and not _is_factory_access_line(release, rel, n)]


def _left_cell_patterns() -> list[re.Pattern[str]]:
    """Every phrase a row of pattern-mapping-rules.md matches, from its first cell before the cell's parenthetical notes,
    as a pattern: an exact-line row quotes its line there. `<X>` and bracketed placeholders other than `[sdlc-root]`
    match any text; a phrase whose literal text has no three-letter word (`<X>`, `, <section>`) is left out."""
    pats = []
    for ln in lint._rules().splitlines():
        if not ln.startswith("| ") or re.match(r"^\|[\s:|-]+\|\s*$", ln):
            continue
        cell = ln.replace("\\`", "\0").split(" | ", 1)[0].split(" (", 1)[0]
        for a, b in re.findall(r"``\s?(.+?)\s?``|`([^`]+)`", cell):
            parts = re.split(r"(<[^>]+>|\[(?!sdlc-root\])[^\]]+\])", (a or b).replace("\0", "`"))
            if not re.search(r"[A-Za-z]{3}", "".join(parts[0::2])):
                continue
            pats.append(re.compile("".join(".+?" if i % 2 else re.escape(s) for i, s in enumerate(parts)), re.IGNORECASE))
    return pats


_BUNDLE_MARKDOWN = ("skills", "process", "agents", "playbooks")
_BUNDLE_KEYS = {"description", "pilot", "fragments", "tree", "seed", "render", "requires", *_BUNDLE_MARKDOWN}


def _factory_files(release: Path) -> list[str]:
    """The skills and process docs of the factory bundle and of every bundle that requires it, per the release's manifest."""
    manifest = json.loads((release / "skeleton" / "manifest.json").read_text())
    bundles = {k: v for k, v in manifest["bundles"].items() if isinstance(v, dict)}
    names = {k for k, v in bundles.items() if k == "factory" or "factory" in (v.get("requires") or {}).get("bundles", [])}
    for k in names:
        unknown = set(bundles[k]) - _BUNDLE_KEYS
        assert not unknown, f"bundle {k} gained {unknown}: decide whether its files need the scan below"
        # A fragment's text lands in a framework file, which the completeness scan doesn't read.
        assert not bundles[k].get("fragments"), f"bundle {k} now injects fragments: scan their text too"
    return sorted({p for k in names for key in _BUNDLE_MARKDOWN for p in bundles[k].get(key, [])})


def _factory_item(release: Path, rel: str, opening: str) -> tuple[int, int, str]:
    """(first line, last line, text) of the one item that starts with `opening`, 1-based and inclusive."""
    lines = (release / rel).read_text().split("\n")
    hits = [i for i, ln in enumerate(lines) if ln.strip().startswith(opening)]
    assert len(hits) == 1, f"{rel}: {len(hits)} lines start {opening!r}; revisit Check 2 row 8"
    start = end = hits[0]
    depth = len(lines[start]) - len(lines[start].lstrip(" "))
    while end + 1 < len(lines) and lines[end + 1].strip() and len(lines[end + 1]) - len(lines[end + 1].lstrip(" ")) > depth:
        end += 1
    return start + 1, end + 1, "\n".join(lines[start : end + 1])


def _is_factory_access_line(release: Path, rel: str, n: int) -> bool:
    return any(rel == r and a <= n <= b for r, o, _h in FACTORY_ACCESS for a, b, _t in [_factory_item(release, r, o)])


def _row_openings(row: str) -> list[str]:
    """Row 8's items by opening words; a table row is named by its first cell, `| <cell> |` here."""
    spans = re.findall(r" (starting|whose first cell is) (?:`` (.+?) ``|`([^`]+)`)", row)
    return [(a or b) if kind == "starting" else f"| {a or b} |" for kind, a, b in spans]


def _row_pairs(row: str) -> set[tuple[str, str]]:
    """(installed file, opening) for each item row 8 lists: its list reads `in <files>, <items>; in <files>, <items>`."""
    listed = row.split("each item found by its opening words: ", 1)[1].split(". An item is", 1)[0]
    pairs = set()
    for clause in re.split(r"; (?=in `)", listed):
        files = re.findall(r"`((?:\.claude|ops/sdlc)/[^`]+)`", clause)
        pairs |= {(f, o) for f in files for o in _row_openings(clause)}
    return pairs


def _factory_row() -> str:
    rows = [r for r in _check2_rows() if "factory's access-control lines" in r]
    assert len(rows) == 1, "Check 2's table needs exactly one row for the factory's access-control lines"
    return rows[0]


# The factory's knowledge-record lines (z-sdlc 4.0.0 on): upstream path, opening words, and the first 16 hex digits of the
# sha256 of the whole item, reviewed at the source the knowledge-dispatch block was reviewed against. Post-operation Check
# 2 row 9 keeps them as upstream wrote them: they describe the files the factory measures and lists. When upstream
# changes one, re-read it (does it still only describe files on disk, and say what happens without a map?), then update.
FACTORY_KNOWLEDGE = [
    ("skills/sdlc-implement/SKILL.md", "- **Knowledge for dispatches:**", "99ed39705369a61c"),
    ("skills/sdlc-revise/SKILL.md", "- **Knowledge for dispatches:**", "99ed39705369a61c"),
    ("skills/sdlc-reproduce/SKILL.md", "- **Knowledge for dispatches:**", "99ed39705369a61c"),
    ("process/factory.md", "- **Knowledge for dispatches:**", "99ed39705369a61c"),
    ("process/factory.md", "Every agent the factory dispatches is meant to read the knowledge its map gives it", "c0f1ad2e7a803fdf"),
    ("process/factory.md", "- **What CD sees.** A dropdown after the Agent record", "ef726102bd179ec8"),
    # 0.8.5: z-sdlc 5.0.0's knowledge-call details reword these two; the reviewed contract keeps the first text.
    ("process/factory.md", "- **How it's recorded.**", ("ddaac924602bdcc1", "304edca2a82553f4")),
    ("process/factory.md", "- **How the writer checks it.**", ("ef10a6999a73f0d5", "ee9482bbe7472143")),
    # 0.8.4: the count of calls to a knowledge service (z-sdlc 4.1.0), which is a Neuroloom project's own case.
    ("process/factory.md", "- **A project whose knowledge is in a service**", "e1f862cf2118979c"),
    # 0.8.1: the PR template's note on the same dropdown (Sleeved's v4.0.0 migration kept it with a warning).
    ("templates/pr_description_template.md",
     "- **Every software factory PR** (code, plan or spec) also carries a dropdown after its agent record", "4c6bc1519526a433"),
]
# Items upstream added after the reviewed contract: absent there, and checked by their sha at the supported tag.
_KNOWLEDGE_AFTER_CONTRACT = {"- **A project whose knowledge is in a service**"}


def _knowledge_item(release: Path, rel: str, opening: str) -> tuple[int, int, str] | None:
    """(first line, last line, text) of a row 9 item: a bullet with its indented continuation lines, or a paragraph to
    the next blank line. None when the release has no line starting with the opening (before z-sdlc 4.0.0)."""
    lines = (release / rel).read_text().split("\n")
    hits = [i for i, ln in enumerate(lines) if ln.strip().startswith(opening)]
    if not hits:
        return None
    assert len(hits) == 1, f"{rel}: {len(hits)} lines start {opening!r}; revisit Check 2 row 9"
    if opening.startswith("- "):
        return _factory_item(release, rel, opening)
    start = end = hits[0]
    while end + 1 < len(lines) and lines[end + 1].strip():
        end += 1
    return start + 1, end + 1, "\n".join(lines[start : end + 1])


def _is_factory_knowledge_line(release: Path, rel: str, n: int) -> bool:
    for r, o, _h in FACTORY_KNOWLEDGE:
        if r == rel:
            item = _knowledge_item(release, r, o)
            if item and item[0] <= n <= item[1]:
                return True
    return False


def _knowledge_row() -> str:
    rows = [r for r in _check2_rows() if "factory's knowledge-record lines" in r]
    assert len(rows) == 1, "Check 2's table needs exactly one row for the factory's knowledge-record lines"
    return rows[0]


class TestFactoryKnowledgeRecordLines:
    """z-sdlc 4.0.0's factory names the knowledge files its runs open and the map's shortcut, `.factory/knowledge.json`.
    Those lines describe files on disk, so the plugin keeps them as upstream wrote them (Check 2 row 9)."""

    def test_each_item_is_the_reviewed_text(self, dispatch_release: Path, release: Path) -> None:
        supported, release = release, dispatch_release
        if _dispatch_source(release) is None:
            assert all(_knowledge_item(release, r, o) is None for r, o, _h in FACTORY_KNOWLEDGE)
            pytest.skip(f"{_TAG} predates the factory's knowledge record")
        for rel, opening, sha in FACTORY_KNOWLEDGE:
            item = _knowledge_item(release, rel, opening)
            if item is None and release != supported and opening in _KNOWLEDGE_AFTER_CONTRACT:
                continue
            assert item, f"{rel}: no item starts {opening!r}: revisit Check 2 row 9"
            # A pin is one reviewed text, or the texts reviewed at the contract and at the supported tag.
            assert _sha(item[2]) in (sha if isinstance(sha, tuple) else (sha,)), \
                f"{rel} item {opening!r} changed upstream ({_sha(item[2])}): re-review it"

    def test_check_2_row_9_names_exactly_these_items(self) -> None:
        assert _row_pairs(_knowledge_row()) == {(_installed(rel), opening) for rel, opening, _h in FACTORY_KNOWLEDGE}

    def test_every_line_that_cites_the_knowledge_record_outside_factory_md_is_an_item(self, release: Path) -> None:
        # The PR template's bullet cites it and was on no list, so Sleeved's v4.0.0 migration kept it only with a warning:
        # the scans that found row 9's first items read skills and process docs, not templates.
        exempt = tuple(f"process/{name}" for name in ("factory.md", "knowledge-routing.md", "sdlc_changelog.md"))
        loose = []
        for top in ("skills", "agents", "process", "templates"):
            for f in sorted((release / top).rglob("*.md")):
                rel = str(f.relative_to(release))
                if rel.startswith(exempt + _NOT_INSTALLED) or "/changelog-archive/" in rel:
                    continue
                for n, line in enumerate(f.read_text().split("\n"), start=1):
                    if "§ The knowledge record" in line and not _is_factory_knowledge_line(release, rel, n):
                        loose.append(f"{rel}:{n}: {line.strip()[:100]}")
        assert not loose, f"lines citing the knowledge record on no Check 2 row 9 item: {loose}"

    def test_no_item_is_also_an_access_control_item(self) -> None:
        assert not {(r, o) for r, o, _h in FACTORY_KNOWLEDGE} & {(r, o) for r, o, _h in FACTORY_ACCESS}


# The upstream knowledge-dispatch source docs/knowledge-routing.md's block translates, reviewed at z-sdlc 4.0.0's source
# (the first 16 hex digits of its sha256, as _sha takes them). When upstream changes it, re-read it, carry the change into
# the plugin's block, and update the hash.
DISPATCH_SOURCE_REVIEWED = "02df47aa93638b4f"


def _dispatch_lines(release: Path, rel: str) -> set[int]:
    return lint.dispatch_block_lines((release / rel).read_text())


def _dispatch_source(release: Path) -> str | None:
    """The knowledge-dispatch source in the release's process/knowledge-routing.md, or None before z-sdlc 4.0.0."""
    doc = (release / "process" / "knowledge-routing.md").read_text()
    start, end = "<!-- MIRROR-SOURCE-START: knowledge-dispatch -->\n", "\n<!-- MIRROR-SOURCE-END: knowledge-dispatch -->"
    return doc.split(start, 1)[1].split(end, 1)[0] if start in doc else None


# The z-sdlc ref the knowledge-dispatch translation and the knowledge-record pins were reviewed at: the v4.0.0 tag,
# where every skill that dispatches an agent carries the block. Its checks run there as well as at the supported tag.
_DISPATCH_REF = os.environ.get("ZSDLC_DISPATCH_REF", "v4.0.0")


@pytest.fixture(scope="module", params=["supported tag", "reviewed contract"])
def dispatch_release(request: pytest.FixtureRequest, release: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    if request.param == "supported tag":
        return release
    if subprocess.run(["git", "-C", str(_UPSTREAM), "rev-parse", "--verify", "--quiet", f"{_DISPATCH_REF}^{{commit}}"],
                      capture_output=True, timeout=10, check=False).returncode != 0:
        # The strict gate (a release, or a supported-version bump) never passes without checking the contract.
        if os.environ.get("REQUIRE_ZSDLC_TAG") == "1":
            pytest.fail(f"REQUIRE_ZSDLC_TAG=1, but ~/Projects/cc-sdlc has no {_DISPATCH_REF} (the reviewed dispatch contract)")
        pytest.skip(f"~/Projects/cc-sdlc has no {_DISPATCH_REF}")
    out = tmp_path_factory.mktemp("zsdlc-contract")
    tar = subprocess.run(["git", "-C", str(_UPSTREAM), "archive", _DISPATCH_REF, "skills", "process", "templates", "skeleton/manifest.json"],
                         capture_output=True, check=True, timeout=60).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(out, filter="data")
    # Only the supported tag may predate the contract: the reviewed one must carry it, or nothing below tests it.
    assert _dispatch_source(out) is not None, f"{_DISPATCH_REF} has no knowledge-dispatch source: it isn't the contract"
    return out


class TestKnowledgeDispatchBlocks:
    """z-sdlc 4.0.0's knowledge-dispatch block, classified apart from the factory's access-control lines: every marked
    copy is upstream's source, which the plugin replaces whole (never keeps), and nothing else is exempted with it."""

    def _marked(self, dispatch_release: Path) -> dict[str, set[int]]:
        out = {}
        for f in sorted(dispatch_release.rglob("*.md")):
            lines = lint.dispatch_block_lines(f.read_text())
            if lines:
                out[str(f.relative_to(dispatch_release))] = lines
        return out

    def test_every_marked_copy_is_upstreams_source(self, dispatch_release: Path) -> None:
        source, marked = _dispatch_source(dispatch_release), self._marked(dispatch_release)
        if source is None:
            assert not marked, f"copies with no source at {_TAG}: {sorted(marked)}"
            pytest.skip(f"{_TAG} predates the knowledge-dispatch block")
        for rel in marked:
            text = (dispatch_release / rel).read_text()
            lines = text.split("\n")
            # One copy at a time: a skill may carry the mirror more than once.
            for a, b in lint.dispatch_block_ranges(text):
                assert "\n".join(lines[a:b - 1]) == source, f"{rel}:{a}: its copy isn't {_TAG}'s source"

    def test_the_source_is_the_one_the_translation_was_reviewed_against(self, dispatch_release: Path) -> None:
        # The plugin's block is a translation of upstream's: a new upstream requirement must be read and carried into
        # it before the plugin moves to that release, so the source is pinned like the gate's other whole-text items.
        source = _dispatch_source(dispatch_release)
        if source is None:
            pytest.skip(f"{_TAG} predates the knowledge-dispatch block")
        assert _sha(source) == DISPATCH_SOURCE_REVIEWED, (
            f"{_TAG}'s knowledge-dispatch source changed ({_sha(source)}): carry what changed into docs/knowledge-routing.md's "
            "block, then pin its hash here")

    def test_each_skill_the_row_names_carries_a_copy(self, dispatch_release: Path) -> None:
        row = self._upstream_row(dispatch_release)
        named = set(re.findall(r"`(sdlc-[a-z-]+)`", row[0].split(" | ", 1)[1]))
        # Each in its entry point, SKILL.md: a copy in a reference file doesn't put the instruction in the dispatch path.
        carried = {rel.split("/")[1] for rel in self._marked(dispatch_release)
                   if rel.startswith("skills/") and rel.count("/") == 2 and rel.endswith("/SKILL.md")}
        assert named <= carried, f"skills {_TAG}'s row names with no copy: {sorted(named - carried)}"

    def _upstream_row(self, dispatch_release: Path) -> list[str]:
        """Upstream's knowledge-dispatch mirror row at the release: exactly one once the release carries the block (a
        source with no row, or a reformatted one, fails rather than skip), none before."""
        rows = [ln for ln in (dispatch_release / "process" / "knowledge-routing.md").read_text().split("\n")
                if ln.startswith("| `knowledge-dispatch` |")]
        if _dispatch_source(dispatch_release) is None:
            assert not rows, f"{_TAG} has a knowledge-dispatch row and no source"
            pytest.skip(f"{_TAG} predates the knowledge-dispatch block")
        assert len(rows) == 1, f"{_TAG} carries the knowledge-dispatch source with {len(rows)} mirror rows: re-review the table"
        return rows

    def test_the_plugins_mirror_row_is_upstreams(self, dispatch_release: Path) -> None:
        upstream = self._upstream_row(dispatch_release)
        ours = [ln for ln in (_ROOT / "docs" / "knowledge-routing.md").read_text().split("\n")
                if ln.startswith("| `knowledge-dispatch` |")]
        assert ours == upstream, f"docs/knowledge-routing.md's row must be {_TAG}'s, word for word: {upstream}"

    def test_only_the_blocks_lines_are_set_apart_from_the_access_control_check(self, dispatch_release: Path) -> None:
        for rel in _factory_files(dispatch_release):
            for n in _dispatch_lines(dispatch_release, rel):
                # A block line is never one of row 8's access-control items: the two are classified apart.
                assert not _is_factory_access_line(dispatch_release, rel, n), f"{rel}:{n} is both a dispatch-block and a row 8 line"


class TestFactoryAccessControlLines074:
    """z-sdlc's factory bundle names `[sdlc-root]/disciplines/` and `[sdlc-root]/knowledge/` as repository paths for its
    write guard and CODEOWNERS. 0.7.3's generic rows rewrote those lines into memory-graph wording, so an installed
    factory doc said agents may write memory entries while the guard and CODEOWNERS govern files."""

    def test_each_item_is_still_upstream_unchanged(self, release: Path) -> None:
        for rel, opening, sha in FACTORY_ACCESS:
            _a, _b, text = _factory_item(release, rel, opening)
            assert _sha(text) == sha, f"{rel} item {opening!r} changed upstream ({_sha(text)}): re-review it before keeping it again"
            assert "provenance_log" not in text, (rel, opening)  # row 8 is not a provenance-scan exemption

    def test_the_bundle_files_come_from_the_manifest(self, release: Path) -> None:
        files = _factory_files(release)
        # The `hygiene` route is a core skill's; the write-grant tripwire, not the bundle scan, sees it.
        assert {rel for rel, _o, _h in FACTORY_ACCESS} - set(files) == {"skills/sdlc-audit/SKILL.md"}, files
        assert {"skills/sdlc-triage/SKILL.md", "process/factory-broker.md"} <= set(files), files

    def test_the_scan_regex_sees_the_concept_rows_phrases(self) -> None:
        for text in ("a parking lot candidate", "the rule file", "the agent's mapped files", "new YAML files",
                     "project-specific files", "see knowledge/testing/", "`agent-communication-protocol.yaml`",
                     "### Cross-File Contradiction", "per-file staleness"):
            assert _ANY_SCAN.search(text), text
        assert len(_concept_row_phrases()) > 50

    def test_every_line_a_scan_or_concept_row_matches_in_the_bundle_is_on_the_list(self, dispatch_release: Path) -> None:
        # At the supported tag and at the reviewed contract, whose factory tree has the dispatch block and the knowledge
        # record: a ninth knowledge-record line, or any other new one, fails here.
        release = dispatch_release
        outside = []
        for rel in _factory_files(release):
            text = (release / rel).read_text()
            # z-sdlc 4.0.0's knowledge-dispatch block is rewritten, never kept: its own class below checks it.
            block = lint.dispatch_block_lines(text)
            for n, line in enumerate(text.split("\n"), start=1):
                if _ANY_SCAN.search(line) and n not in block and not _is_factory_access_line(release, rel, n) \
                        and not _is_factory_knowledge_line(release, rel, n):
                    outside.append(f"{rel}:{n}: {line.strip()[:100]}")
        assert not outside, f"factory bundle lines no Check 2 row 8 item covers (review each; keep it there, or give it a rule): {outside}"

    def _release_lines(self, release: Path) -> list[tuple[str, int, str]]:
        out = []
        for f in sorted(release.rglob("*.md")):
            rel = str(f.relative_to(release))
            if not (rel.startswith(_NOT_INSTALLED) or rel.startswith(lint._BARE_EXEMPT_FILES)):
                out += [(rel, n, line) for n, line in enumerate(f.read_text().split("\n"), start=1)]
        return out

    def test_every_line_elsewhere_that_looks_like_a_write_grant_is_on_the_list(self, release: Path) -> None:
        outside = _grant_lines_outside_row_8(release, self._release_lines(release))
        assert not outside, f"lines that say what an agent may write, on no Check 2 row 8 item: {outside}"

    def test_the_write_grant_tripwire_sees_each_grant_verb(self, release: Path) -> None:
        for verb in _GRANT_VERBS:
            for text in (f"Agents may {verb} discipline files.", f"An agent can {verb} the knowledge YAMLs."):
                assert _grant_lines_outside_row_8(release, [("skills/sdlc-plan/SKILL.md", 9999, text)]) == [
                    f"skills/sdlc-plan/SKILL.md:9999: {text}"], text

    def test_the_other_hygiene_instructions_match_no_scan_or_row(self, release: Path) -> None:
        for rel, opening in UNTOUCHED_HYGIENE:
            _n, line = _one_line(release, rel, opening)
            assert "knowledge entry" in line, (rel, opening)  # still an instruction that acts on the grant
            assert not _ANY_SCAN.search(line), f"{rel} {opening!r} now matches {_ANY_SCAN.search(line).group(0)!r}: put it on row 8"
            # An exact-line Pass 1 row quotes its line in its first cell; none may reach these paragraphs.
            hits = [pat.pattern[:60] for pat in _left_cell_patterns() if pat.search(line)]
            assert not hits, f"{rel} {opening!r}: a row of pattern-mapping-rules.md matches it: {hits}"
        row = _factory_row()
        assert "`sdlc-implement`" in row and "`sdlc-execute`" in row and "no row matches" in row

    def test_their_path_tokens_are_exempt_through_row_8_not_a_rule_family(self, release: Path) -> None:
        files = set(_factory_files(release))
        occ = [(rel, n) for rel, n, _fam, _l in lint._upstream_occurrences()
               if rel in files and n not in _dispatch_lines(release, rel)]
        assert len(occ) >= 20, occ  # 4 on each Off-limits bullet, 1 on `- CODEOWNERS on`, 3 in Enablement step 9
        _factory_row()  # exempt only once the row exists
        assert all(_is_factory_access_line(release, rel, n) for rel, n in occ), occ

    def test_check_2_row_8_names_exactly_these_items_by_installed_file_and_opening_words(self) -> None:
        row = _factory_row()
        assert row.startswith("| 8 |"), row[:20]
        # Each listed file with its own item's opening words, so naming an item under the wrong file fails.
        assert _row_pairs(row) == {(_installed(rel), opening) for rel, opening, _h in FACTORY_ACCESS}, _row_pairs(row)
        # A raw `|` would split the row into extra table cells; the runbook row is named by its first cell.
        assert "`| E2 |`" not in row and " whose first cell is `E2`" in row
        assert "any other line in these files is checked as usual" in row
        # Matched by opening words at run time, so a read added upstream must void it, as row 6's does.
        assert "it is not exempt but a **REGRESSION**" in row
        assert "/implement_guard.py`" in row and "/test_codeowners.py`" in row
        # check_commits refuses the factory's own files and GOVERNING_KNOWLEDGE; SDLC_HYGIENE only labels the PR.
        assert "`check_commits`" in row and "`GOVERNING_KNOWLEDGE`" in row and "`SDLC_HYGIENE`" not in row
        assert "the one instruction" not in row
        assert "indented deeper" in row  # the extent rule for the wrapped items
        assert "\\`" not in row


class TestReleaseResidueHasAHome:
    def test_every_path_token_falls_in_a_family_with_a_rule_row(self, release: Path) -> None:
        rules = lint._rules()
        unregistered: dict[str, str] = {}
        missing: dict[str, str] = {}
        occ = lint._upstream_occurrences()
        assert len(occ) > 150, f"inventory looks wrong: only {len(occ)} occurrences"
        for rel, n, family, _line in occ:
            if family == "EXEMPT" or _is_presence_line(release, rel, n):
                continue
            if _is_factory_access_line(release, rel, n):
                _factory_row()  # exempt only once the row exists
                continue
            marker = lint._FAMILY_MARKERS.get(family)
            if marker is None:
                unregistered.setdefault(family, f"{rel}:{n}")
            elif marker not in rules:
                missing.setdefault(family, marker)
        assert not unregistered, f"{_TAG} phrasings with no registered rule family: {unregistered}"
        assert not missing, f"families whose rule row is gone from pattern-mapping-rules.md: {missing}"

    def test_every_bare_provenance_mention_has_a_row_or_is_a_file_presence_line(self, release: Path) -> None:
        rules = lint._rules()
        homeless = []
        for rel, n, family, line in lint._upstream_bare_provenance():
            if _is_presence_line(release, rel, n):
                _presence_row()  # exempt only once the row exists
                continue
            marker = lint._FAMILY_MARKERS.get(family)
            if marker is None or marker not in rules:
                homeless.append(f"{family} at {rel}:{n}: {line.strip()[:100]}")
        assert not homeless, homeless


def _one_line(release: Path, rel: str, opening: str) -> tuple[int, str]:
    lines = (release / rel).read_text().split("\n")
    hits = [(n, ln) for n, ln in enumerate(lines, start=1) if ln.strip().startswith(opening)]
    assert len(hits) == 1, f"{rel}: {len(hits)} lines start {opening!r}; re-review the 0.7.2 lists"
    return hits[0]


_MIGRATE = "skills/sdlc-migrate/SKILL.md"
# sdlc-migrate's lines that name the agent-context-map and stay as upstream has them: post-operation
# Check 6 step 4's closed list (opening words, sha16 of the line at the supported tag). §3.3 is kept
# as a region, from its adapter-delegation line (pinned below) to the next heading.
MAP_LINES_KEPT = [
    ("Source-to-project path mappings", "47a96489beddac46"),
    ("| **Context map** |", "bd415513d285500f"),
    ("Read and follow `[sdlc-root]/process/project-section-markers.md`", "3901f4dd0ee4a04f"),
    ("**Step 0 — Load exclusion list before any writes.**", "3d2ca31e877f2e62"),
    ("- `knowledge/**/*.yaml` the project doesn't have yet", "387f9b76a669a1b6"),
    ("3. For each moved/renamed file:", "65e6e64c70b8df7d"),
    ("# Verify all agent-context-map paths resolve", "b3f7333095ff1e66"),
    ("- All agent-context-map paths resolve:", "a8d5c9d1bd859bf3"),
    # 0.7.3: the lines that capitalise the name, which the case-sensitive scans never saw.
    ("### 3.3 Update Agent-Context-Map (if needed)", "d49ebc51f87ba4ec"),
    ("> - Agent-context-map paths all resolve", "1a928ad5d9b3148b"),
    ("- Agent-context-map paths updated:", "9c49908a5b6a761e"),
    ("- Agent-context-map agent names and project-specific mappings", "7a0e19ed78d5fa68"),
]
# §3.3's output in the report, which says "context-map" only and so is on no map-line list; the
# knowledge-update handler has it written as n/a when no map is on disk.
_NEW_ROLES_LINE = ("- New agent roles added to context-map: N [list roles]", "a3928112c323287b")
_LOOP_LINE = ("for path in $(grep -E '^\\s+- ' [sdlc-root]/knowledge/agent-context-map.yaml", "20c506f437718dc8")
_MAP_ADAPTER_SKIP = ("**Adapter delegation:** If the adapter declares a `knowledge-update` phase and the project has no `agent-context-map.yaml`", "c8eb53d09c7e63bc")
_RECOVERY_LINE = "3. Manually re-apply project customizations from the backup"
_RECOVERY_SHA = "d0195705507fe214"
# §3.4's two lines that would have an agent edit the map: pattern-mapping-rules.md rewrites each by exact line. And from
# z-sdlc 4.0.1, §3.4's adapter line, whose "skip steps 4 and 5" would contradict the rows that make those steps search
# Neuroloom's memory: its replacement says they do, and names no map. Seven lines start `**Adapter delegation:**`, so the
# opening runs to the condition.
MAP_LINES_REWRITTEN = [
    ("→ Suggest: add to agent-context-map.yaml", "8863b9a287ad2125"),
    ("- Agent knowledge wiring → edit `agent-context-map.yaml`", "11c3852a0c84a9df"),
    _MIGRATE_ADAPTER_34,
]


class TestAgentContextMapLines:
    """Sleeved's 3.0.0 migration (plugin 0.7.1) kept §3.4's map-editing lines by Check 2b's reporting
    list, and post-operation Check 6 step 4 then called two lines regressions. Every line of the
    supported sdlc-migrate that names the map must now be on Check 6 step 4's closed list or have a
    rewrite row."""

    def _step4(self) -> str:
        return " ".join(_audit().split("4. All operations:", 1)[1].split("**Action on failure:**", 1)[0].split())

    def test_every_map_line_is_kept_by_the_list_or_rewritten_by_a_row(self, release: Path) -> None:
        lines = (release / _MIGRATE).read_text().split("\n")
        start, skip = _one_line(release, _MIGRATE, _MAP_ADAPTER_SKIP[0])
        assert _sha(skip) == _MAP_ADAPTER_SKIP[1], "§3.3's adapter line changed upstream: re-review the §3.3 region"
        end = next(n for n in range(start + 1, len(lines) + 1) if lines[n - 1].startswith("### "))
        kept = {_one_line(release, _MIGRATE, o)[0]: (o, h) for o, h in MAP_LINES_KEPT + [_LOOP_LINE]}
        rewritten = {_one_line(release, _MIGRATE, o)[0]: (o, h) for o, h in MAP_LINES_REWRITTEN}
        unlisted, scanned = [], set()
        for n, line in enumerate(lines, start=1):
            # Any case: Audit 5 greps with -i, and halted on `> - Agent-context-map paths all resolve` (Sleeved, 0.7.2).
            if "agent-context-map" not in line.lower():
                continue
            scanned.add(n)
            if _is_presence_line(release, _MIGRATE, n) or start <= n < end:
                continue
            entry = kept.get(n) or rewritten.get(n)
            if entry is None:
                unlisted.append(f"{n}: {line.strip()[:100]}")
                continue
            assert _sha(line) == entry[1], f"sdlc-migrate:{n} changed upstream ({_sha(line)}): re-review it"
        assert not unlisted, f"sdlc-migrate lines naming the map on neither list: {unlisted}"
        # The scan above must ignore case: four lines capitalise the name, and each must still be listed or in §3.3.
        capitalised = {n for n, line in enumerate(lines, start=1) if any(m != m.lower() for m in re.findall(r"(?i)agent-context-map", line))}
        uncovered = [n for n in capitalised if n not in kept and n not in rewritten and not start <= n < end]
        assert capitalised and not uncovered, f"lines that capitalise the map's name, unlisted: {uncovered or 'none found'}"
        assert capitalised <= scanned, "the scan must ignore case, or it skips the capitalised lines' hash pins"

    def test_no_other_file_of_sdlc_migrate_names_the_map_unlisted(self, release: Path) -> None:
        listed = {"skills/sdlc-migrate/references/recovery-procedures.md": [(_RECOVERY_LINE, _RECOVERY_SHA)]}
        unlisted = []
        for f in sorted((release / "skills" / "sdlc-migrate").rglob("*.md")):
            rel = str(f.relative_to(release))
            if rel == _MIGRATE:
                continue
            for n, line in enumerate(f.read_text().split("\n"), start=1):
                if "agent-context-map" not in line.lower():
                    continue
                hit = next((sha for o, sha in listed.get(rel, []) if line.strip().startswith(o)), None)
                if hit is None:
                    unlisted.append(f"{rel}:{n}: {line.strip()[:100]}")
                else:
                    assert _sha(line) == hit, f"{rel}:{n} changed upstream ({_sha(line)}): re-review it"
        assert not unlisted, unlisted
        assert _RECOVERY_LINE in self._step4()

    def test_check_6_step_4_lists_the_kept_lines(self) -> None:
        step4 = self._step4()
        for opening, _h in MAP_LINES_KEPT:
            assert opening in step4, opening
        assert "`**Adapter delegation:**` up to the next heading" in step4

    def test_the_new_roles_report_line_is_upstreams(self, release: Path) -> None:
        n, line = _one_line(release, _MIGRATE, _NEW_ROLES_LINE[0])
        assert _sha(line) == _NEW_ROLES_LINE[1], f"sdlc-migrate:{n} changed upstream ({_sha(line)}): re-review knowledge-update's n/a line"
        lifecycle = " ".join((_ROOT / "references" / "adapter-lifecycle.md").read_text().split())
        assert "`New agent roles added to context-map: n/a (no map: the adapter holds the knowledge layer)`" in lifecycle

    def test_the_rules_rewrite_the_two_wiring_lines(self) -> None:
        rules = lint._rules()
        for opening, _h in MAP_LINES_REWRITTEN:
            assert opening in rules, opening


def _lifecycle_flat() -> str:
    return _flat_text((_ROOT / "references" / "adapter-lifecycle.md").read_text())


def _step_11() -> str:
    return _lifecycle_flat().split("11. **Take the copies Neuroloom holds**", 1)[1].split("## post-file-write", 1)[0]


def _migrate_recovery() -> str:
    return _lifecycle_flat().split("**Migrate recovery.**", 1)[1].split("**The manifest snapshot (migrate).**", 1)[0]


def _plain(text: str) -> str:
    return _flat_text(text).replace("**", "")


def _check(audit: str, n: str) -> str:
    return audit.split(f"### Check {n} ", 1)[1].split("\n### ", 1)[0]


class TestZsdlc310Behaviour:
    """z-sdlc 3.1.0 changed behaviour the handler acts on that no line pin above covers: what a migration's audit
    counts as taken, bundle-only runs (a debut after a migration, or a bundle asked for by name), kept knowledge
    YAMLs, and §4.1's own adapter line. Each test reads upstream's text at the supported tag first, so it fails
    again, with the cause in view, if upstream rewords the behaviour away."""

    def test_step_11_hands_the_files_it_took_to_the_migrations_audit(self, release: Path) -> None:
        # Migrate's test for a file the adapter took leaves out one upstream added since source_version, and from
        # 3.1.0 7b judges a migration's audit by the list migrate passes alone. Step 11 also takes the files §2.1
        # copied because upstream added them, so without its list the audit reports them missing. The list goes
        # through the transaction log, as the run's decisions do, so it survives until §4.4.
        migrate = _flat_text((release / _MIGRATE).read_text())
        assert "was in upstream's `source_files` at `source_version` (so not one upstream added since)" in migrate
        assert "pass their paths: [files the adapter took]" in migrate
        methodology = _flat_text((release / "skills/sdlc-audit/references/compliance-methodology.md").read_text())
        assert "it uses the list of files the adapter took that the migration passes instead: any other file off disk is missing" in methodology
        step11 = _step_11()
        assert "Log each file this step takes as a `knowledge_file_taken` event" in step11
        assert "add the `file` of every `knowledge_file_taken` event this run logged to the auditor prompt's `[files the adapter took]`" in step11

    def test_each_run_records_its_kind_beside_its_snapshot(self, release: Path) -> None:
        # z-sdlc's own test for a bundle-only run is source_version already at the target when the run starts. The
        # run's manifest snapshot holds the manifest from before the run, never rewritten, and the run's own
        # adapter_run_recorded event keeps the answer with its target and bundles, which nothing else records: in a
        # new session the recovery reads the run from it. A missing event can't be the test: an ordinary migration
        # that halts in post-file-write, before §2.1b, has no knowledge-update event either. Post-operation takes the
        # snapshot when no earlier phase did, so a bundle of files post-file-write doesn't apply to has one too.
        migrate = _flat_text((release / _MIGRATE).read_text())
        assert "**Already up to date?** If `source_version` equals `[target_tag]`, the project is already on the latest release." in migrate
        assert "With one, this is a **bundle-only run**" in migrate
        header = _flat_text(_audit()).split("## Shared Checks", 1)[0]
        assert "Tell one by this run's manifest snapshot (`adapter-lifecycle.md` § The manifest snapshot): its `source_version` already equals `[target_tag]`, compared as text" in header
        assert 'which is z-sdlc\'s own test (§1.1, "Already up to date?")' in header
        assert "so the test holds at recovery time and in a new session too" in header
        for where, text in (("audit header", header), ("migrate recovery", _migrate_recovery())):
            # the old classifier keyed on a missing knowledge-update event; a run's target may still be read from a phase_start
            assert "2.1b" not in text and "phase_start` event for phase" not in text, where
        snapshot = _lifecycle_flat().split("**The manifest snapshot (migrate).**", 1)[1].split("**The workspace check.**", 1)[0]
        assert "(`post-file-write` step 0 or `knowledge-update` step 0, or `post-operation` step 0 when neither ran" in snapshot
        assert "earlier runs' copies are never deleted automatically (a run that crashed mid-rewrite may have left its copy as the only good manifest): list them for CD to remove" in snapshot
        assert "so this copy is the manifest as it was before the run, uncommitted keys included" in snapshot
        assert "In a linked worktree the copy and its folder live in that worktree's git directory, which `git worktree remove` deletes." in snapshot
        assert "it logs an `adapter_run_recorded` event in `.sdlc-transaction-log`, once per run and even when the copy fails" in snapshot
        assert "Its fields: `ts` (UTC, as `date -u +%Y-%m-%dT%H:%M:%SZ` prints it), `run_id`, `event`, `phase`, `snapshot` (whether the copy was made), `target_tag` (the run's `[target_tag]`);" in snapshot
        assert "Nothing else records the run's target or the commit it started from, and **Migrate recovery** reads the run from this event." in snapshot
        assert "there the undo can save nothing else, and restores the manifest as **Migrate recovery** step 4 says, then deletes the copy" in snapshot
        for field in (
            "`head`: what `git rev-parse -q --verify HEAD` prints, or `null` outside a git repository or before the first commit",
            "`toplevel`: what `git rev-parse --show-toplevel` prints, or `null` outside a git repository",
            "`bundle_only`: a JSON boolean, true when the copy's `source_version` equals `[target_tag]` as strings (the live manifest's, which §4.5 hasn't rewritten yet, if the copy failed)",
            "`bundles`: each bundle this run installs, those that passed §1.0 (a `requires` bundle CD accepted included) or the debut it is (§4.7), but not one already installed or one CD skipped; `[]` for none",
        ):
            assert field in snapshot, field
        # A run is found by its own ID and the commit it started from, never by clocks.
        assert "%cI" not in _lifecycle_flat()
        ku = _lifecycle_flat().split("## knowledge-update", 1)[1].split("## post-file-write", 1)[0]
        pfw = _lifecycle_flat().split("## post-file-write", 1)[1].split("### Dispatch", 1)[0]
        for where, text in (("knowledge-update step 0", ku), ("post-file-write step 0", pfw)):
            assert "if no earlier phase of this run did, with its `adapter_run_recorded` event" in text, where
            assert text.index("**the manifest snapshot** (top of this file)") < text.index("`preflight.md` check 0"), where
        assert "Before the first dispatch of the run, on a migration, first take **the manifest snapshot**" in pfw
        assert "with its `adapter_run_recorded` event, before anything here can halt" in ku
        # post-operation is warn-continue: a failed copy can't stop its checks.
        assert "A failed copy halts `post-file-write` and `knowledge-update` before any write" in snapshot
        assert "(its pre-flight refreshes just the adapter's version)" not in snapshot
        post_op = _lifecycle_flat().split("## post-operation", 1)[1].split("### Failure handling", 1)[0]
        assert "**the manifest snapshot** (top of this file) if no earlier phase of this run did" in post_op
        assert "If the copy fails, report that as the first REGRESSION and run the checks anyway" in post_op
        assert "Log its `adapter_run_recorded` event if this run has none yet" in post_op

    def test_migrate_recovery_follows_the_runs_record(self, release: Path) -> None:
        # §4.7 installs an accepted debut as its own run once the migration is done, on a tree that still holds the
        # migration's uncommitted writes: the "Clean" branch would undo those writes with the debut's. A bundle-only
        # run keeps source_version at the target, so a plain re-run stops at "Already on"; HEAD predates the
        # migration, so `git checkout` of the manifest would roll the migration's manifest back; and an ordinary
        # migration that also installed a bundle CD named loses it with the manifest, or never recorded it. Each
        # step's rules are checked inside that step, so one moved to the wrong step fails.
        migrate = _flat_text((release / _MIGRATE).read_text())
        assert "install it after this run's own steps, as a bundle-only run of that one bundle" in migrate
        assert "It is a run of its own, with its own run ID" in migrate
        assert "One whose files are on disk but isn't recorded there is an install that stopped partway" in migrate
        assert "§4.5b titles its entry `## YYYY-MM-DD: Installed the <bundle> bundle (z-sdlc vX.Y.Z)`" in migrate
        lifecycle = _lifecycle_flat()
        assert "its message names the run's ID and ends with its operation's recovery from this table" in lifecycle
        assert "Follow **Migrate recovery** below, in order." in lifecycle
        recovery = _migrate_recovery()
        labels = ["1. **Find the run, and ask when it isn't certain.**", "2. **Save everything first**", "3. **Decide whether the tree was clean.**", "4. **Undo.**", "5. **Re-run.**"]
        assert all(s in recovery for s in labels) and [recovery.index(s) for s in labels] == sorted(recovery.index(s) for s in labels)
        step = {n + 1: recovery.split(labels[n], 1)[1].split(labels[n + 1], 1)[0] if n + 1 < len(labels) else recovery.split(labels[n], 1)[1] for n in range(len(labels))}
        expect = {
            1: (
                'First, if `git ls-files -u` lists a path a migration writes (step 3 names them), stop: a merge, a pull or a stash left a conflict there, and `.sdlc-manifest.json` may not even parse; CD resolves it and starts step 1 again.',
                'Read `.sdlc-transaction-log` whole, skipping any line that isn\'t JSON: `jq -cR \'fromjson? | select((.run_id? | type) == "string" and (.run_id | startswith("migrate-")))\' .sdlc-transaction-log`.',
                "Order the runs by each one's first line in the log.",
                "A run's `head` is **here** when it is `null` and `HEAD` doesn't resolve, or when it is an ancestor of `HEAD` (`git merge-base --is-ancestor <head> HEAD`; a `null` head is an ancestor of any `HEAD`).",
                "It is **elsewhere** when it resolves, isn't an ancestor of `HEAD`, a local branch contains it (`git branch --contains <head>` names one), and the tree is clean under the migration's paths (below): the run was made, and left, on that branch.",
                "When such a branch exists but the tree isn't clean there, ask CD, naming the branch and the changed paths, whether these are this run's writes carried here (the head counts as here, with `HEAD` moved) or other work, with the run left on that branch (elsewhere); headless: stop with the question.",
                'Any other `head`, one that no longer resolves or that no local branch contains (after an amend or a rebase), counts as here with `HEAD` moved (Holding a result, below).',
                "The tree is **clean under the migration's paths** when `git status --porcelain` lists none of the paths a migration writes (step 3 names them) and no stash made after the run touches them (below).",
                "**A stash made after the run** is one whose commit time (`git log -1 --format=%ct stash@{n}`) isn't earlier than the run's start, the earliest `ts` among its lines that parses (`jq -nrR --arg id <run_id> '[inputs|fromjson?|select(.run_id? == $id)|(.ts? // empty)|(try fromdateiso8601 catch empty)]|min' .sdlc-transaction-log`; every stash counts when none parses), that touches a path a migration writes (`git stash show --include-untracked --name-only stash@{n}`, from git 2.32, plus `git diff --name-only stash@{n}^1 stash@{n}^2` for what it had staged; with older git, add `git ls-tree -r --name-only stash@{n}^3` when that commit exists, for the stash's new files), and that no `adapter_stash_restored` or `adapter_stash_rejected` event for this run names.",
                "This procedure never pops or drops a stash: wherever such a stash would decide a question, stop, name the run by its ID, show CD each such stash (its `stash@{n}`, its commit, read now with `git rev-parse stash@{n}` since a pop removes it and renumbers the rest, its message and its files), and ask which it is. If it holds this run's writes, CD restores them from it by hand into this working tree, with no conflict left (above), and answers restored; git may keep the stash, so the answer is what lets recovery pass it. If it isn't this run's, CD says so. Log the answer as an `adapter_stash_restored` or `adapter_stash_rejected` event (`ts`, `run_id`, `event`, `stash`: the commit shown at the stop) and start step 1 again. Headless: stop with the list.",
                "An **open** run has an `adapter_run_recorded` event whose `toplevel` is this working tree's (`git rev-parse --show-toplevel`; both `null` outside a git repository, and a `null` one is this tree's after `git init` when `.sdlc-manifest.json.pre-migrate-<run_id>` is beside the manifest) and whose `head` isn't elsewhere, no `adapter_run_recovered` event, and a result that no commit holds (below).",
                'The run is the one whose ID the halt message or the report names, or that CD names.',
                "A named run that was already closed (`branch` `closed`, `closed-alone` or `committed`): say so and stop. One already recovered (`branch` `clean` or `not-clean`): say so. Its re-run may still be owed, since step 4 logs the event before step 5 and fixing the cause can take a session. Take this tree's **last undo**: the latest `adapter_run_recovered` event with `branch` `clean` or `not-clean` of a run whose `toplevel` is this tree's, together with the `adapter_run_recovered` event before it when that one belongs to a later run (step 3's **Recover** undid that later run first). When the named run's event is one of them, the last undo's run has its `head` here, no `migrate-` run's first line in the log comes after the last undo, no run in this tree is open, and `.sdlc-manifest.json` doesn't hold the last undo's run's result (Holding a result, below, read from the file), name that run to CD and go to step 5 for it; then, if the last undo includes a later run, ask `/sdlc-migrate` for that run's bundles only if CD says they still need installing. Otherwise stop.",
                "One whose `toplevel` is another tree's: recover it from that tree while `git worktree list` still shows it; otherwise its saved copies went with the tree, so tell CD and offer to close it, alone (`closed-alone`). One whose `head` is elsewhere: if its branch has a commit holding its result, say it was committed on that branch and stop; otherwise tell CD to switch this tree to that branch and recover the run here, since its record and snapshot live in this tree; if another worktree has the branch checked out, CD frees it there first or closes the run here, alone (`closed-alone`).",
                "When nothing names a run, as in a new session, don't pick one: list the open runs, each with its `failure`, `warning` and `post_operation_regression` events, and ask CD, for each, whether to recover it or close it (headless: stop with the list); each answer stands as that run's answer in step 3, and a run an earlier answer already closed or recovered is skipped.",
                'Add one line: "N other runs carry no record; name one to recover it."',
                'If no run is open, look at the newest `migrate-` run with no event and no `adapter_run_recovered` event that got past Phase 1 (a line of it contains `point_of_no_return`, or it logged a `mutation` event): unless a commit holds its result (A run with no event, below), it wrote files before this plugin recorded it, so name it to CD ("wrote files before this plugin recorded it; name it to recover it"), to recover first. Then, if this tree\'s last undo (above) passes the test above, with its first condition (the named run\'s event) taken as met, tell CD its re-run may still be owed, name its run, and offer step 5 for it as above (headless: stop with it). If neither applies, tell CD there\'s nothing to undo here.',
                'Whether or not any run is open, add one line for each unrecovered run of this tree whose `head` is elsewhere and whose branch has no commit holding its result: "run <run_id> is on branch <branch>; switch there to recover it."',
                "If git tracks `.sdlc-transaction-log` (`git ls-files --error-unmatch .sdlc-transaction-log` succeeds), tell CD to commit the recovery's events with its other changes: a branch switch or a checkout of the log loses them and reopens the run.",
                'Outside a git repository or before the first commit, no run closes by itself: CD closes each finished run once.',
                '**Closing** a run keeps its writes as they are: log its `adapter_run_recovered` event (step 4) with `branch` `closed`, `closed-alone` or `committed` (below), and it is never listed or tested again.',
                "A close also closes every earlier open run in this tree, with no question, only when the closed run's writes are in this tree: CD closed one of this tree's open runs from the list or by Keep in step 3 (`branch` `closed`), or a commit `HEAD` reaches holds its result, or CD says its writes are in commits `HEAD` reaches. Every other close closes that run alone: a run on another branch, or another tree's run, that CD closes here is logged `closed-alone`, and one closed because a commit `HEAD` can't reach or a rebased commit holds its result is logged `committed`.",
                "Name to CD every run a close takes with it, and for a bundle-only one whose bundles aren't in this tree's `.sdlc-manifest.json` (`installed_bundles`), tell CD to install them again as step 5's bundle-only bullet says, answering its predecessor question as step 5 says.",
                'Close a run when CD says to; when a commit `HEAD` reaches holds its result, with `branch` `committed`, telling CD and undoing nothing, whichever way the run was found; or when CD says its writes are in the commits `HEAD` moved through.',
                "Act on the list's answers latest run first: closing changes no file, so **Stacked** (below) never stops it.",
                "If CD's answers close a run but recover an earlier one, say why that can't work (the earlier run's undo would reach under the closed one) and ask again.",
                "**Holding a result.** A commit holds a migration's result when its `.sdlc-manifest.json` has a `source_version` at the run's `target_tag` or later and every bundle the run installs in `installed_bundles`; it holds a bundle-only run's when every bundle the run installs is there.",
                'Compare versions by `sort -V` after taking a leading `v` off both, and only when both are then `N.N.N`: a SHA, `"unknown"`, a missing value, no `HEAD`, or a manifest git doesn\'t track holds nothing.',
                "Check each commit on a local branch that changes the manifest and descends from the run's `head` (`git log --branches --ancestry-path --format=%H ^<head> -- .sdlc-manifest.json`), or every one when `head` is `null` or doesn't resolve (`git log --branches --format=%H -- .sdlc-manifest.json`), each with `git show <commit>:.sdlc-manifest.json`; when `head` is moved or doesn't resolve, check `HEAD`'s own manifest too.",
                'Skip the commits an `adapter_holding_rejected` event for this run names.',
                'A holding commit that `HEAD` reaches (`git merge-base --is-ancestor <commit> HEAD`) means the run was committed.',
                "One that `HEAD` can't reach counts only when `HEAD` still equals the run's `head`, no worktree has any branch that contains it checked out (`git worktree list --porcelain`), and the tree is clean under the migration's paths: then the run was committed on that branch (`git branch --contains <commit>` names it), so it isn't open, and a named one stops with that branch's name, logging nothing.",
                "Otherwise ask CD once for each group of holding commits the same branches contain, showing those commits, every branch that contains them and the worktrees that have any of those branches checked out, whether this run's own writes were committed there (they weren't if this tree still has them uncommitted): yes closes the run, alone, with `branch` `committed`; no means those commits don't hold its result, and is logged as an `adapter_holding_rejected` event (`ts`, `run_id`, `event`, `commits`) so the question isn't asked again about those commits. Headless: stop with the question.",
                '**A run with no event** has no `head` or bundle list: a commit holds its result when the manifest at `HEAD` is at or past the target its `run_start` or `phase_start` gives (Its record, below), compared as above; with no target there, it counts as held unless CD names it, and once CD gives a target, test that.',
                "It never counts as held when its snapshot's `source_version` equals its target (a bundle-only run under plugin 0.7.4): ask CD.",
                "**The rebased-branch search.** When no local branch contains `head`, also take the commits on local branches that `HEAD` can't reach (`git log --branches --not HEAD --format=%H -- .sdlc-manifest.json`, or `git log --branches --format=%H -- .sdlc-manifest.json` when `HEAD` doesn't resolve) that pass the test above, and show them, with their branches, in the moved-`HEAD` question that follows; never count them on their own.",
                "When `HEAD` moved (above) or now differs from the run's `head`, and no commit holds its result, `HEAD` moved for another reason (another session's commit, a pull, a branch switch, an amend): show CD `git log --oneline --stat <head>..HEAD` (`git log --oneline --stat HEAD` when `head` is `null`, `git log --oneline --stat -20 HEAD`, saying so, when `head` doesn't resolve, and nothing from `git log` when `HEAD` is unborn), the `git status` paths and any commits the rebased-branch search found, and ask which of those commits hold the run's writes, naming the earlier open runs a `closed` would take with it. Commits `HEAD` reaches close it with `branch` `closed`, since its writes are then in this branch's history; only commits the rebased-branch search found close it alone with `branch` `committed`, as does an answer that doesn't say which; none means go on. Headless: stop with the question.",
                "**Its record.** An open run's event gives its `[target_tag]`, whether it was a bundle-only run (`post-operation-audit.md` § A bundle-only run) and the bundles it installs; its snapshot is the one under its own run ID.",
                'A run with no event is recovered only when CD names it. Take its `[target_tag]` from its `run_start` or `phase_start` (`details.target_tag`, `details.target` or `details.to`, or a top-level `to_version` or `target_version`) and confirm it with CD, or ask CD when none is there, and take its bundles from CD.',
                "It is bundle-only when its snapshot's `source_version` equals `[target_tag]`; with no snapshot, it stopped before this plugin's first phase and so before §4.5, so compare the live manifest's `source_version` instead. When neither can say, treat the tree as not clean (step 3).",
                "Never restore a run's snapshot when the manifest at `HEAD` holds its result or a later release than the snapshot's, and never `git checkout` the manifest of a run with no event while an earlier run is open.",
                '**Stacked.** However the run was found, if a later run in this tree is open, or was closed with `branch` `closed`, this run is stacked under it.',
                'Under an open one: stop, change nothing, and tell CD to recover that later run first, by its ID. Under a closed one: this run can only be closed, since its writes lie under writes CD kept.',
                'A later run with no event and no `adapter_run_recovered` event counts only if it got past Phase 1 (a line of it contains `point_of_no_return`, or it logged a `mutation` event) and no commit holds its result: show it to CD, who recovers it first by naming it or goes on (headless: stop).',
            ),
            2: (
                ", whatever happens next, in `<dir>` = `$(git rev-parse --git-path sdlc-undo)/<timestamp>/` (inside the repository's git directory, which `--git-path` finds even in a worktree or submodule where `.git` is a file: untracked, and not cleared like a temp directory, though a linked worktree's goes with `git worktree remove`; give CD the path).",
                "If any save step fails, undo nothing (outside a git repository, where every git step fails, copy `.sdlc-manifest.json` to `.sdlc-manifest.json.pre-undo-<timestamp>` and save nothing else; step 4's not-clean branch then restores the manifest alone):",
                '`git diff --binary > <dir>/pre-undo.patch` (what a checkout would throw away; staged changes stay in the index, except a staged manifest, which step 4 may unstage: the patch reversed onto the saved copy gives it back) and a copy of every untracked file `git status --porcelain -z --untracked-files=all` lists, at its path under `<dir>/new/` (`-z` keeps a path with spaces whole), and a copy of `.sdlc-manifest.json` itself at `<dir>/sdlc-manifest.json` whatever git makes of it (a git-ignored manifest is in neither the patch nor that list).',
            ),
            3: (
                "Show CD the `git status` paths and ask whether the tree was clean (everything committed) when the run started and nothing has changed it since the run stopped, but only for a run that is alone on its commit: it has an event and a snapshot, it isn't a bundle-only run, its `head` equals `HEAD` now, its snapshot equals the manifest at its `head` (`git show <head>:.sdlc-manifest.json` and the snapshot, each through `jq -S .`, both commands succeeding), no later `migrate-` run in the log got past Phase 1, and no other `migrate-` run in this tree is uncommitted.",
                "Uncommitted here means a run with an event whose result no commit holds, unless its `adapter_run_recovered` event has `branch` `clean` and comes before this run's first line, or a run with no event that got past Phase 1 and whose result no commit holds.",
                'Outside a git repository or before the first commit, no run is alone.',
                "If a stash made after the run touches the migration's paths (step 1), stop as step 1 says before asking.",
                "Git can't tell one run's writes from another's, or from another session's, so every other run takes the not-clean branch without being asked; with no one to ask, the answer is no.",
                "Git overrules a yes: a staged change other than upstream's `.claude/agent-memory/` deletions, a change outside `.claude/`, `ops/sdlc/`, `CLAUDE.md`, `.github/`, `.gitignore`, `docs/_index.md` and `.sdlc-manifest.json` (the paths a migration writes), or an untracked `.sdlc-manifest.json` means the tree wasn't clean.",
                'Leave `.sdlc-transaction-log` out of the check and out of the undo: upstream appends to it on every run, and the recovery reads it.',
                "**An earlier open run.** When an open run starts before this one, use the list's answer for it if step 1 asked (close is Keep, recover is Recover); otherwise ask CD about the nearest (the latest that starts before this run), by its ID: keep it or recover it (headless: stop with the question).",
                '**Keep** closes it and, with it, every earlier open run (step 1, naming them to CD), and this run goes on to steps 4 and 5.',
                "**Recover:** finish this run's step 4, remove this run's §4.5b changelog entry as step 5 says, recover the earlier run with these same steps, and then, only if CD says this run's bundles still need installing, ask `/sdlc-migrate` for them by name (§1.0) (a debut's migration offers it again at §4.7 when it re-runs).",
            ),
            4: (
                "Before putting a snapshot back, name to CD each bundle that the live manifest's `installed_bundles` has, the snapshot's lacks, and a later run's event lists but this run's doesn't (step 5 installs those again): its files stay, but the restored manifest no longer records it, so tell CD to install it again once step 5's re-run is done, as step 5's bundle-only bullet says, answering its predecessor question as step 5 says.",
                "**Clean:** everything `git status` lists is the run's: restore each changed tracked file with `git checkout -- <path>` (`.sdlc-manifest.json` from the run's manifest snapshot when there is one), then put back each staged deletion with `git restore --staged -- <path>` (this re-tracks the file and leaves its text as it is, including any path §2.1a step 4 fixed, which the re-run fixes again; step 2 saved no copy of it), and only then remove each new file step 2 copied to `<dir>/new/`, never a path git lists only after `.gitignore` is put back.",
                "**Not clean, or not sure:** change nothing, with one exception: if this run's §4.5 has already rewritten `.sdlc-manifest.json` (a post-operation REGRESSION, or a run that reached the target tag) and the manifest is changed here (`git status --porcelain -- .sdlc-manifest.json` lists it, or git doesn't track it), put it back alone. First, if it is staged (`git diff --cached --quiet -- .sdlc-manifest.json` fails), unstage it with `git restore --staged -- .sdlc-manifest.json` (`git rm -q -f --cached -- .sdlc-manifest.json` when there is no `HEAD`: `-f` because git refuses when the index differs from the file, and `--cached` leaves the file; step 2's copy and patch hold what the index held), also for a bundle-only run, and tell CD it is now unstaged; otherwise the index keeps the run's version, which the next commit records and a checkout copies back. Then put it back from the run's **manifest snapshot** (below), which holds it as it was before the run, uncommitted keys included; without a snapshot, `git checkout -- .sdlc-manifest.json` when git tracks it, and when git doesn't either, CD sets its `source_version`, `source_version_sha` and `last_applied_contract_id` back by hand to the run's from-release (in its report).",
                'Show CD the list and the saved copies; CD undoes the rest by hand.',
                "**For a bundle-only run**, the snapshot is its own, never the migration's beside it, and putting it back keeps the live `last_applied_contract_id`: a bundle-only run never changes it, so a difference came from the migration before it.",
                'Without a snapshot it never uses `git checkout`, since `HEAD` can predate that migration: remove the bundles its event lists, or that CD gave (step 1), from `installed_bundles`, and their labels from `bundle_fragments`, by hand.',
                "Then log an `adapter_run_recovered` event in `.sdlc-transaction-log` (`ts` as for the run's event, `run_id`, `event`, `branch`: `clean` or `not-clean` here, `closed`, `closed-alone` or `committed` when step 1 closes the run), so step 1 no longer lists the run.",
            ),
            5: (
                'Every "re-run `/sdlc-migrate`" or "run `/sdlc-migrate` again" this plugin prints, in a halt message, a report or `recovery-procedures.md`, means this step. Fix the cause the halt names first. Then, from the run\'s record:',
                '**A bundle-only run:** remove each entry starting `## YYYY-MM-DD: Installed the <bundle> bundle` that its §4.5b added to `[sdlc-root]/process/sdlc_changelog.md`, if it got that far and uncommitted (`git diff HEAD -- [sdlc-root]/process/sdlc_changelog.md` shows it added, or there is no `HEAD`, or git doesn\'t track the file), then ask `/sdlc-migrate` for each bundle its event lists, or that CD gave (step 1), by name (§1.0), which installs again a bundle whose files are on disk but unrecorded. A plain re-run stops at "Already on [target_tag]".',
                "**A migration that was installing bundles CD named** (§1.0, with a migration; its event lists them): remove the entry starting `## YYYY-MM-DD: Migrated to z-sdlc vX.Y.Z` that its §4.5b added, if it is still there and uncommitted (`git diff HEAD -- [sdlc-root]/process/sdlc_changelog.md` shows it added, or there is no `HEAD`, or git doesn't track the file), then re-run it naming those bundles again. The manifest that went back, or a run that stopped before §4.5, has no record of them.",
                "**Any other migration:** remove the entry starting `## YYYY-MM-DD: Migrated to z-sdlc vX.Y.Z` that its §4.5b added, if it is still there and uncommitted (`git diff HEAD -- [sdlc-root]/process/sdlc_changelog.md` shows it added, or there is no `HEAD`, or git doesn't track the file), then re-run `/sdlc-migrate`.",
                "In each, answer **adopt** to a bundle's predecessor question only when it asks about files a run wrote: the bundle is this run's or one this procedure says to install again, its run's event lists it or CD gave it (step 1), that run got past Phase 1 (a line of it contains `point_of_no_return`, or it logged a `mutation` event), and every path the question names is one that run's release of the bundle listed. `post-file-write` changed those files on disk, so they no longer match the bundle's, and any predecessor the project had before that run was put to CD in its Phase 1. Any other predecessor question (about a bundle no such run wrote, a path a newer release added to the bundle, or a retry after a crash in Phase 1) is about the project's own files: CD answers it (headless: stop with it). On the not-clean branch, at its drift questions, take upstream's version for the files this run already wrote.",
            ),
        }
        for n, sentences in expect.items():
            for sentence in sentences:
                assert sentence in step[n], (n, sentence)
        # Every step's sentences stay in order, and nothing in a step goes unpinned, so a sentence added later that
        # contradicts one of these fails here (step 4 carries the restore guard, step 5 the re-run choice).
        for n in (1, 2, 3, 4, 5):
            positions = [step[n].index(s) for s in expect[n]]
            assert positions == sorted(positions), f"step {n}'s sentences moved out of order"
            leftover = step[n]
            for sentence in expect[n]:
                leftover = leftover.replace(sentence, "", 1)
            unpinned = re.sub(r"(^|\s)-\s+", " ", leftover).strip()[:200]
            assert re.fullmatch(r"[\s\-]*", leftover), f"step {n} has text no test pins: {unpinned!r}"
        # Nothing sits between the block's heading and step 1 except its one-line lead.
        assert recovery.split(labels[0], 1)[0].strip() == "For a halt or a REGRESSION in `/sdlc-migrate`, in this order:"
        for gone in ("the last `adapter_run_recorded` event", "undo it first", "invocation_args", "was committed after it started",
                     "Outside a git repository or before the first commit, no run counts as committed", "waits until CD has dealt with",
                     "phase_start` event for phase", "%cI", "goes on to step 5.", "These runs aren't asked, and take",
                     "the bundles its event lists from", "has no `run_end`", "earlier runs carry no record",
                     "a result the manifest at `HEAD` doesn't hold", "a `phase_start` for phase 2 or later",
                     "--format=%H <head>..HEAD -- .sdlc-manifest.json", "git log --all", "git branch -a --contains",
                     "left a snapshot (`sdlc-undo/<run_id>/manifest-before.json`)", "Otherwise, as in a new session",
                     "whose run's writes came along to this branch uncommitted", "`installed_bundles` at `HEAD`", "Closing one of this tree's runs also closes every earlier",
                     "`git stash show --name-only stash@{n}`", "in the question below", "apply it in this tree", "once per branch",
                     "which closes it alone", "tell CD to pop it (`git stash pop`)", "base isn't the run's `head` or a descendant",
                     "git stash pop", "git stash drop", "with no clocks", "(a run with no event: its first line's `ts`)",
                     "select(.run_id==$id)", "which is logged as an `adapter_stash_rejected` event",
                     "A named run that was already recovered or closed", "answer **adopt** if it asks a bundle's predecessor question",
                     "Ask CD whether the tree was clean (everything committed) when the run started only", "(its copy is saved)",
                     "`stash`: its commit, from `git rev-parse stash@{n}`", "put it back alone from the run's **manifest snapshot**",
                     "answering **adopt** if asked", "if no later `migrate-` run has a line in the log",
                     "with its own run standing for the named one"):
            assert gone not in recovery, gone
        assert "6. **" not in recovery, "Migrate recovery has five steps; recovery-procedures.md says steps 1 to 5"
        # step 1's bullets in order: closing, holding a result, its record, stacked
        bullets = ["**Closing**", "**Holding a result.**", "**Its record.**", "**Stacked.**"]
        assert [step[1].index(b) for b in bullets] == sorted(step[1].index(b) for b in bullets)
        # Every printed "re-run" a halted or failed run can reach points at step 5; CD reads these lines.
        audit = _audit()
        raw_procedures = (_ROOT / "references" / "recovery-procedures.md").read_text()
        places = {
            "audit failures": audit.split("### /sdlc-migrate failures", 1)[1].split("\n### ", 1)[0],
            "lifecycle regressions, operational": lifecycle.split("If post-operation finds regressions in a migration:", 1)[1].split("- Operational layer:", 1)[1].split(" - Knowledge layer:", 1)[0],
            "lifecycle regressions, knowledge": lifecycle.split("If post-operation finds regressions in a migration:", 1)[1].split("- Knowledge layer:", 1)[1].split(" - ", 1)[0],
            "unfinished-initialize halt": lifecycle.split("finish the initialize with initialize's recovery, then run `/sdlc-migrate` again", 1)[1][:80],
            "empty-workspace halt": lifecycle.split("seeds upstream's knowledge at the project's release), then `/sdlc-migrate` again", 1)[1][:80],
            "workspace-id halt": lifecycle.split("add the id of this project's workspace and re-run", 1)[1][:80],
            "telemetry report": (_ROOT / "references" / "content-merge-audits.md").read_text().split("Recovery:\n1. Follow migrate's recovery", 1)[1].split("```", 1)[0],
            "procedures principle 1": raw_procedures.split("1. **A halt follows its operation's recovery; a crash resumes.**", 1)[1].split("\n", 1)[0],
            "preflight Failure 0": (_ROOT / "references" / "preflight.md").read_text().split("Then, before re-running", 1)[1][:120],
        }
        for name in ("Post-operation regressions", "Neuroloom API unreachable", "Neuroloom auth invalid", "Crash before `point_of_no_return`",
                     "Crash during file writes", "Manifest at `[target_tag]`, but knowledge entries errored",
                     "A seed file is rejected", "Sentinel version tag still old", "Crash after `point_of_no_return`",
                     "Crash during `knowledge-update`", "Discipline re-seed partial error", "Malformed PROJECT-SECTION marker"):
            places[name] = raw_procedures.split(f"| {name}", 1)[1].split("\n", 1)[0]
        for where, text in places.items():
            assert "Migrate recovery step 5" in _plain(text), where
        bundle_row = _plain(raw_procedures.split("| A bundle-only run halted", 1)[1].split("\n", 1)[0])
        for phrase in ("Migrate recovery (`adapter-lifecycle.md` § Halts and their recoveries), steps 1 to 5", "not-clean branch",
                       "Remove each `Installed the <bundle> bundle` entry",
                       "ask `/sdlc-migrate` for each bundle its `adapter_run_recorded` event lists, or that CD gave, by name (§1.0)",
                       "(with none, its bundles' records are removed by hand)",
                       "the manifest comes back only from that run's own snapshot",
                       "answer its predecessor question as Migrate recovery step 5 says"):
            assert phrase in bundle_row, phrase
        assert "see \"Manifest at `[target_tag]`, but knowledge entries errored or the sentinel tag is stale\" in Step 2 below" in raw_procedures
        # The recovery lines outside the block restate it; each is pinned whole, so one can't drift from it.
        whole = (
            ('references/adapter-lifecycle.md', "| `/sdlc-migrate` | **Save, then undo only a clean run, then re-run.** `sdlc-migrate` has no dirty-tree check, and git can't tell a run's writes from changes that were there before it (CD's own edits, an initialize never committed, or an earlier run's uncommitted writes, such as the migration a debut install follows). Follow **Migrate recovery** below, in order. | Nothing is lost on any path: the patch and copies hold every change, and Neuroloom's writes are idempotent upserts, so the re-run repeats them safely. |"),
            ('references/adapter-lifecycle.md', "- Operational layer: migrate's recovery (**Halts and their recoveries**, top of this file). It includes `.sdlc-manifest.json`, which upstream has rewritten by the time anyone acts on the report (this phase is warn-continue), so a clean run's undo restores it with the files. Re-run as **Migrate recovery** step 5 says: a bundle-only run, or a migration that was installing bundles CD named, asks for those bundles by name."),
            ('references/adapter-lifecycle.md', '- Knowledge layer: re-run `/sdlc-migrate` as **Migrate recovery** step 5 says — idempotent upsert will re-apply correctly. A bundle-only run sent no seed, so it has nothing to re-send.'),
            ('references/recovery-procedures.md', '| A bundle-only run halted (a bundle asked for by name, or §4.7\'s debut once a migration is done) | **Retry it by name.** Follow **Migrate recovery** (`adapter-lifecycle.md` § Halts and their recoveries), steps 1 to 5: a bundle-only run takes the not-clean branch, and the manifest comes back only from that run\'s own snapshot (with none, its bundles\' records are removed by hand). Remove each `Installed the <bundle> bundle` entry the run added to the SDLC changelog, as **Migrate recovery** step 5 says, then ask `/sdlc-migrate` for each bundle its `adapter_run_recorded` event lists, or that CD gave, by name (§1.0), which installs again a bundle whose files are on disk but unrecorded, and answer its predecessor question as **Migrate recovery** step 5 says. A plain re-run stops at "Already on [target_tag]". |'),
            ('references/recovery-procedures.md', "| Manifest at `[target_tag]`, but knowledge entries errored or the sentinel tag is stale | **Knowledge layer incomplete.** Not for Check 5's no-op WARN, or a stale tag after a bundle-only run, whose Check 5 doesn't compare the label: neither needs anything. Otherwise, re-send the failed entries, or follow migrate's recovery (`adapter-lifecycle.md` § Halts and their recoveries) and re-run as **Migrate recovery** step 5 says. It saves the tree first, so what §4.5 recorded (a new `declined_files` entry and its rationale, say) stays in the saved patch or copies (outside a git repository nothing is saved, so copy `.sdlc-manifest.json` aside first), and only then puts the manifest back from the run's snapshot (§ The manifest snapshot) where **Migrate recovery** step 4's guard allows (git alone would drop uncommitted keys, such as an uncommitted port's). |"),
            ('references/recovery-procedures.md', '1. **A halt follows its operation\'s recovery; a crash resumes.** A phase that halts names its recovery from `adapter-lifecycle.md` § Halts and their recoveries (a migration saves everything, undoes only a run that began on a clean tree, and is re-run; an initialize keeps its writes and is finished by hand). A run that crashed without a halt message is resumable: there is no "undo" for a completed batch ingest, and `knowledge_id` upsert and PROJECT-SECTION marker preservation make a re-run of `/sdlc-migrate` safe. Every re-run of `/sdlc-migrate` in this file means `adapter-lifecycle.md` § Halts and their recoveries, **Migrate recovery** step 5: a bundle-only run, or a migration that was installing bundles CD named, names those bundles. An initialize re-run after a crash reports "Already initialized" once Phase 4 has made the agents, so it is finished by hand as the table says.'),
            ('references/recovery-procedures.md', '| Post-operation regressions | `post-operation` reports a REGRESSION (the telemetry assertion included). The handler is `warn-continue`, so upstream goes on to write the new manifest. | The report lists each regression. | Follow migrate\'s recovery in `adapter-lifecycle.md` § Halts and their recoveries: save first, then undo only a run that began on a clean tree, the manifest included (restoring files without it leaves a manifest that says "already on" the target). Then re-run as **Migrate recovery** step 5 says. |'),
            ('references/recovery-procedures.md', "| Sentinel version tag still old after `knowledge-update` | `post-operation` Check 5 (sentinel carries the current version tag) or its migrate check on `[target_tag]` | Check 5's WARN (the run's `knowledge-update` sent nothing and no entry matched exactly for the no-op send) is expected: the tag stays until the next seed call, and an undo and re-run would send nothing again and repeat it. Anything else is a REGRESSION. The manifest is written anyway. | For the WARN, nothing. For a REGRESSION: search the sentinel again, since the server updates its tag after the re-seed. If it is still stale, the knowledge layer is at an intermediate state: follow migrate's recovery (`adapter-lifecycle.md` § Halts and their recoveries), which puts the manifest back even on a tree that wasn't clean, so §1.1 sees the old version, then re-run as **Migrate recovery** step 5 says. |"),
            ('references/post-operation-audit.md', '1. Follow migrate\'s recovery in `adapter-lifecycle.md` § Halts and their recoveries: save first, then undo only a run that began on a clean tree. It includes `.sdlc-manifest.json`, which upstream writes after this audit (`warn-continue`): left alone, it says "already on" the target'),
            ('references/content-merge-audits.md', "1. Follow migrate's recovery in adapter-lifecycle.md § Halts and their recoveries"),
        )
        for rel, line in whole:
            assert line in (_ROOT / rel).read_text().splitlines(), (rel, line[:80])
        telemetry_items = (_ROOT / "references" / "content-merge-audits.md").read_text().split("Recovery:\n1. Follow migrate's recovery", 1)[1].split("```", 1)[0]
        assert telemetry_items.startswith(" in adapter-lifecycle.md § Halts and their recoveries\n2. File a plugin bug with this run_id: {run_id}\n3. ")
        stale = raw_procedures.split("| Manifest at `[target_tag]`, but knowledge entries errored", 1)[1].split("\n", 1)[0]
        assert "where **Migrate recovery** step 4's guard allows" in stale and "whatever `git status` shows" not in stale
        broken = raw_procedures.split("| Manifest at `[target_tag]`, but the workspace feels broken", 1)[1].split("\n", 1)[0]
        assert "A bundle-only run that halted has its manifest at `[target_tag]` too" in broken
        # The two rules that would forbid step 4's hand edits and step 5's changelog removal give way to them.
        assert "except as **Migrate recovery** steps 4 and 5 say" in raw_procedures.split("2. **Never delete to recover.**", 1)[1].split("\n", 1)[0]
        assert "except as **Migrate recovery** step 4 says" in raw_procedures.split("**Do not edit `.sdlc-manifest.json`", 1)[1].split("\n", 1)[0]
        # The diagnosis no longer guesses the run, and reads the whole log.
        diagnose = raw_procedures.split("### Step 1: Diagnose", 1)[1].split("### Step 2", 1)[0]
        assert "tail -n" not in diagnose and "The last `run_start` marks" not in diagnose
        assert "Which run to recover: adapter-lifecycle.md § Halts and their recoveries, Migrate recovery step 1" in diagnose
        assert "select((.run_id? | type) == \"string\" and (.run_id | startswith(\"migrate-\")))" in diagnose
        # A halt or a report names the run, so step 1 can find it, and REGRESSIONs are logged with it.
        cma = (_ROOT / "references" / "content-merge-audits.md").read_text()
        assert cma.count("Run: {run_id}\nRecovery: the operation's, in adapter-lifecycle.md § Halts and their recoveries") == 5
        assert "{if HALT: the run ID, the specific file, count, and recovery instruction}" in (_ROOT / "agents" / "neuroloom-transformer.md").read_text()
        assert "Run:       {run_id}" in audit.split("## Output Format", 1)[1]
        assert "on a migration as a `post_operation_regression` event in `.sdlc-transaction-log` (`ts` as for the run's `adapter_run_recorded` event, `run_id`, `event`, `phase`: `post-operation`, `check`, `file`), so **Migrate recovery** step 1 can list it" in lifecycle

    def test_post_operation_expects_no_seed_in_a_bundle_only_run(self, release: Path) -> None:
        # A bundle-only run's knowledge-update doesn't run, so Check 5's [target_tag] label and its no-op WARN
        # (which needs a knowledge-update that sent nothing) don't apply. Check 1's count over HEAD and Check 6's
        # "map this run created" would charge a debut with the uncommitted migration before it.
        migrate = _flat_text((release / _MIGRATE).read_text())
        assert "this is a **bundle-only run**, which writes the bundle's files and nothing else" in migrate
        assert "§4.5 keeps `source_version` and `last_applied_contract_id`" in migrate
        assert "§4.5 has put the project on `[target_tag]`" in migrate
        assert "Nothing else is copied, removed or merged: §2.1a–§2.5 and Phase 3 have no changes to apply, and the adapter's `knowledge-update` doesn't run." in migrate
        audit = _flat_text(_audit())
        header = audit.split("## Shared Checks", 1)[0]
        assert "**A bundle-only run**" in header
        assert "On a migration that isn't bundle-only, the file still holds the previous version's" in header
        assert "except in a bundle-only run, where it is already `[target_tag]`" in _flat_text(_check(_audit(), "4"))
        assert "In a bundle-only run, don't compare its label" in _check(_audit(), "5")
        assert "In a bundle-only run, skip this count" in _flat_text(_check(_audit(), "1"))
        assert "In a bundle-only run, a map on disk predates the run" in _flat_text(_check(_audit(), "6"))
        migrate_checks = audit.split("### /sdlc-migrate After the shared checks", 1)[1].split("### /sdlc-port", 1)[0]
        assert "**Sentinel at the target** (not in a bundle-only run, Check 5)" in migrate_checks
        item6 = _lifecycle_flat().split("6. **Knowledge layer reachable**", 1)[1].split("7. **", 1)[0]
        assert "in a bundle-only run, exactly one sentinel and no label check" in item6
        summary = _lifecycle_flat().split("**After `/sdlc-migrate`:**", 1)[1].split("### Failure handling", 1)[0]
        sentinel_bullets = [b for b in summary.split(" - ") if "sentinel" in b.lower()]
        assert sentinel_bullets and all("not in a bundle-only run" in b for b in sentinel_bullets), sentinel_bullets
        assert "Except in a bundle-only run, the manifest's `source_version` still holds the pre-migration value here" in summary

    def test_step_11_lists_upstreams_change_to_a_kept_knowledge_yaml(self, release: Path) -> None:
        # ad9bd13: migrate leaves a knowledge YAML kept on disk to knowledge-update, "which updates it or lists
        # upstream's changes to it for CD". This plugin doesn't merge files, so it must list the change. `diff`
        # exits 1 when the files differ, which they do here, and -N covers a file new in this release.
        n, line = _presence_line(release, _MIGRATE, "- **Every other file there**")
        assert "which updates it or lists upstream's changes to it for CD" in line, n
        step11 = _step_11()
        assert "A kept knowledge YAML whose upstream text changed" in step11
        assert "`diff -uN <OLD>/<path> <NEW>/<path>`" in step11 and "exit 1 means they differ" in step11
        # Only the entries this run sent, or found current, are in Neuroloom; the classifier's held-back ones are in the report.
        assert "Neuroloom now holds upstream's new text for each of its entries step 6 sent or step 4 found already current; one step 4 held back (a conflict, a protected row, or one the project removed) is in the migration report instead. The copy on disk (the project's edit, or an older copy nothing merged) stays as it is: this plugin doesn't merge files." in step11

    def test_the_handlers_na_lines_match_upstreams_and_its_skip_says_why(self, release: Path) -> None:
        # From 3.1.0 migrate's own §4.1 line writes the map line as n/a; the handler's copy must say the same words,
        # or a run following both writes two different report lines. The handler keeps its own skip because
        # upstream decides at its pre-flight, and Step 1c has every run follow the release's copy, so "the copy it
        # started with" was the wrong reason.
        na = "n/a (no map: the adapter holds the knowledge layer)"
        _n, line = _one_line(release, _MIGRATE, "**Adapter delegation:** When the knowledge layer is the adapter's")
        assert f"write the report's map line as `{na}`" in line
        assert "**1c. Follow the release's own rules.**" in _flat_text((release / _MIGRATE).read_text())
        para = _lifecycle_flat().split("**No agent-context-map: skip `sdlc-migrate` §3.3 and §4.1's map check.**", 1)[1].split("### Procedure", 1)[0]
        for report_line in ("All agent-context-map paths resolve", "Agent-context-map paths updated", "New agent roles added to context-map"):
            assert f"`{report_line}: {na}`" in para, report_line
        assert "Neuroloom holds the knowledge layer" not in para
        assert "follows the copy it started with" not in _lifecycle_flat()
        assert "a run that began with a map that step 11 then removed" in para


class TestInlineConditionalScan:
    def test_the_only_upstream_hits_are_the_auditors_detector_list(self, release: Path) -> None:
        patterns = ("(Neuroloom projects:", "(skip for Neuroloom", "(Neuroloom projects use")
        hits = []
        for f in sorted(release.rglob("*.md")):
            rel = str(f.relative_to(release))
            if rel.startswith(_NOT_INSTALLED) or rel.startswith(lint._BARE_EXEMPT_FILES):
                continue
            for n, line in enumerate(f.read_text().split("\n"), start=1):
                if any(p in line for p in patterns):
                    hits.append((rel, line.strip()))
        if not hits:
            # After 4.1.0 the auditor's detector list greps patterns that name no adapter, so nothing
            # upstream matches Check 3 and its exemption has nothing to cover. The list must still be there.
            auditor = (release / "agents/sdlc-compliance-auditor.md").read_text()
            for item in ("- `\\([A-Z][A-Za-z-]* projects:`", "- `\\(skip for [A-Z]`", "- `\\([A-Z][A-Za-z-]* projects use`"):
                assert item in auditor, item
            return
        assert all(rel == "agents/sdlc-compliance-auditor.md" for rel, _ in hits), hits
        # Check 3's exemption (4.1.0 and earlier): a list item that opens with the pattern in backticks.
        assert all(re.match(r"- `\((Neuroloom projects:|skip for Neuroloom|Neuroloom projects use)`( — |$)", ln) for _, ln in hits), hits
        assert len(hits) == 3


_INGEST = "skills/sdlc-ingest/SKILL.md"
INGEST_KEPT = [
    ("| Validated, testable rules |", "90c062c710db64c9"),
    ("| Promising but unvalidated insights |", "51bbf6f2e8addb42"),
    ("| Cross-discipline insights |", "4cf0142f050e5340"),
    ("**Parking lot entry format:**", "89aee91d1ee1f4a4"),
    ("**Knowledge file placement:**", "7392adf79cc2b63e"),
    ("- `files-created`:", "7347d2c5e6cb1e55"),
    ("- `files-updated`:", "8e103932d24c15f1"),
    ("SUMMARY: [total new rules] rules extracted across [count] knowledge files,", "ce2eb58bd09792b0"),
    ("KNOWLEDGE FILES", "933bba56847da6d3"),
    ("Created: [list of new YAML files with rule count]", "d3e7a968c8b93d00"),
    ("Updated: [list of existing files with new rule count]", "000fa2e1b79ecbd2"),
    # Kept except its one README read (F5): `[sdlc-root]/knowledge/README.md` § "spec_relevant Field"
    # becomes `[sdlc-root]/process/knowledge-routing.md` § "spec_relevant Field".
    ("**`spec_relevant` tagging:**", "ac1cd31b5d672717"),
]
INGEST_REPLACED = [
    ("- Write new YAML files or append to existing ones", "ac615dea967c6fa6"),
    ("- Update the knowledge store's `README.md` to list new files", "2fdb515d7837268f"),
    ("- If new files are created, add them to the README's structure listing", "107591a06dea8ece"),
    ("### 6. Wire to Agents", "2d6ede173123eaed"),
    ("### 7. Provenance", "70d985194016566d"),
    ("AGENT WIRING", "6c512b7a5a0743fc"),
    ("Unmapped discipline: [if no agents map to this discipline] | n/a", "25a2eb236045ecb9"),
    ("wired to [count] agents. [count] items to parking lot", "8e04c90558d40e9d"),
    ("| \"I'll skip wiring since I created the files\" |", "28785041f735d2fc"),
    ("| \"I'll wire to all agents\" |", "e6e376b6e8aeaad4"),
    ("- **Uses:** file reading, existing knowledge stores (for deduplication)", "1d0fd9348513b793"),
    ('- Continue existing rule ID sequences', "f9cdfcce9dc64f7b"),
    ('- **ID** — sequential within its file', "1f5d1faaf1eef889"),
    ("**If the discipline doesn't have YAML conventions yet:**", "ad90c890882f1acd"),
    ('- **Downstream:** after ingestion', "58acaa824b550008"),
    ("**Rule format (follow existing conventions in the target knowledge store):**", "6eeee68bb13804fe"),
    ('| "I\'ll create new YAML conventions for this discipline" |', "244971ccf6cfd356"),
    ("- If the target discipline already has YAML files", "00e244c343b46e51"),
    # Round 4: the last two lines that sent the writer to file-mode conventions or an inert field.
    ("Organize extracted rules into structured YAML files", "99fd7e82e147bc8c"),
    ("- If ingested knowledge is likely spec-relevant", "4c1046d01a1337c3"),
]


class TestSdlcIngestWritesFiles:
    def _section(self) -> str:
        rules = lint._rules()
        head = "**`sdlc-ingest` writes files; its Post-Execution Transform sends them"
        return rules.split(head, 1)[1].split("**Fenced code blocks are structurally exempt", 1)[0]

    def test_kept_and_replaced_lines_are_still_upstreams(self, release: Path) -> None:
        for opening, sha in INGEST_KEPT + INGEST_REPLACED:
            _n, line = _one_line(release, _INGEST, opening)
            assert _sha(line) == sha, f"sdlc-ingest line {opening!r} changed upstream ({_sha(line)}): re-review it"

    def test_the_rules_name_each_line(self) -> None:
        section = self._section()
        for opening, _h in INGEST_KEPT + INGEST_REPLACED:
            assert opening.strip() in section, opening

    def test_check_2_row_7_exempts_the_two_destination_rows(self) -> None:
        row = next(r for r in _check2_rows() if r.startswith("| 7 |"))
        assert "`.claude/skills/sdlc-ingest/`" in row
        assert "`Validated, testable rules`" in row and "`Promising but unvalidated insights`" in row


class TestSdlcAuditWireRows:
    """sdlc-audit's prune triage sends "wire" to sdlc-ingest step 6; Sleeved's 0.7.1 install had the
    transformer improvise memory_store copies tagged sdlc:agent: there. Two exact-line rows replace
    them, so each row's line must still be upstream's, word for word."""

    LINES = [
        ("skills/sdlc-audit/SKILL.md",
         "Wiring uses the same flow as sdlc-ingest step 6 — present candidate agents, update `[sdlc-root]/knowledge/agent-context-map.yaml`."),
        ("skills/sdlc-audit/references/compliance-methodology.md",
         "- **Wire:** Run the wiring flow from sdlc-ingest step 6 — present candidate agents, let CD select, update `[sdlc-root]/knowledge/agent-context-map.yaml`."),
    ]

    def test_each_rows_line_is_upstreams(self, release: Path) -> None:
        rules = lint._rules()
        for rel, text in self.LINES:
            assert (release / rel).read_text().count(text) == 1, rel
            assert f"``{text}``" in rules, text


_METHODOLOGY = "skills/sdlc-audit/references/compliance-methodology.md"


class TestComplianceMethodologyRows073:
    """No row wrote compliance-methodology.md's 6b table or 6k.1 exclusion list, so Sleeved's 3.0.0 migration
    on 0.7.1 left them in file-mode form and Check 2 called the list's map line a REGRESSION. The rows that
    write them are scoped to their section; these pins say the lines they match are still upstream's, once each."""

    # (opening words, sha16 of the line at the supported tag)
    LINES_6K1 = [
        ("- `[sdlc-root]/knowledge/agent-context-map.yaml` itself", "25b6e5d955bd1b00"),
        ("- `README.md` files", "d4c8293ac548f773"),
    ]
    HEADER_6B = ("| Directory | Purpose |", "5628acd9623d90d6")
    HEADING_6B = ("### 6b. Knowledge Stores (`[sdlc-root]/knowledge/`)", "e3afa07604c9207d")

    def _section(self, release: Path, heading: str) -> list[str]:
        lines = (release / _METHODOLOGY).read_text().split("\n")
        start = next(i for i, ln in enumerate(lines) if ln.startswith(heading))
        end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("#"))
        return lines[start:end]

    def test_the_6k1_lines_are_upstreams_and_in_step_6k1(self, release: Path) -> None:
        lines = (release / _METHODOLOGY).read_text().split("\n")
        excl = lines.index("Exclude from orphan detection:")
        for opening, sha in self.LINES_6K1:
            n, line = _one_line(release, _METHODOLOGY, opening)
            assert _sha(line) == sha, f"compliance-methodology.md:{n} changed upstream ({_sha(line)}): re-review its row"
            assert excl < n - 1 <= excl + 3, f"{opening!r} is no longer in 6k.1's exclusion list"

    def test_the_6b_header_is_upstreams_and_every_row_names_a_folder(self, release: Path) -> None:
        n, line = _one_line(release, _METHODOLOGY, self.HEADER_6B[0])
        assert _sha(line) == self.HEADER_6B[1], f"compliance-methodology.md:{n} changed upstream ({_sha(line)})"
        section = self._section(release, "### 6b. ")
        assert line in section
        rows = [ln for ln in section if ln.startswith("|")][2:]  # past the header and the separator
        assert rows and all(re.fullmatch(r"\| `[a-z-]+/` \| [^|]+ \|", ln) for ln in rows), rows

    def test_the_6b_heading_is_upstreams_and_has_its_row(self, release: Path) -> None:
        n, line = _one_line(release, _METHODOLOGY, self.HEADING_6B[0])
        assert line == self.HEADING_6B[0] and _sha(line) == self.HEADING_6B[1], f"compliance-methodology.md:{n} changed upstream"
        assert f"| `` {line} `` " in lint._rules()


class TestSdlcReflectContextAndResearchDryLine073:
    """The rows sdlc-reflect's and sdlc-research's lines reach depend on upstream's wording of them."""

    def test_reflect_still_writes_the_session_context(self, release: Path) -> None:
        _n, line = _one_line(release, "skills/sdlc-reflect/SKILL.md", "**Context format:**")
        assert line.startswith("**Context format:** `[session: {brief-slug}]`"), line
        assert "`[session: {slug}]`" in lint._rules()

    def test_research_dry_note_still_says_ingest_produces_knowledge_yaml(self, release: Path) -> None:
        _n, line = _one_line(release, "skills/sdlc-research/SKILL.md", "- **DRY notes:**")
        assert "`sdlc-ingest` produces knowledge YAML in `[sdlc-root]/knowledge/`." in line, line



def _structure(lines: list[str]) -> tuple[int, int, int]:
    """Audit 1's fenced-block, bullet and table-row counts (bullets outside fences; no header or separator rows)."""
    sep = re.compile(r"^\|[\s:|-]+\|\s*$")
    fence, fences, bullets, rows = False, 0, 0, 0
    for i, ln in enumerate(lines):
        if ln.startswith("```"):
            fences, fence = fences + 1, not fence
            continue
        if fence:
            continue
        bullets += bool(re.match(r"^\s*[-*] ", ln))
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if re.match(r"^\|.*\|.*\|\s*$", ln) and not sep.match(ln) and not sep.match(nxt):
            rows += 1
    return fences // 2, bullets, rows


def _apply_ingest_drops(lines: list[str]) -> list[str]:
    """What pattern-mapping-rules.md § "`sdlc-ingest` writes files" removes, applied to upstream's text."""
    out, i = [], 0
    while i < len(lines):
        s = lines[i].strip()
        if s.startswith(("- Update the knowledge store's `README.md` to list new files",
                         "- If new files are created, add them to the README's structure listing",
                         "| \"I'll wire to all agents\" |")):
            i += 1
            continue
        if lines[i].startswith("### 6. Wire to Agents"):
            out += ["### 6. Wire to Agents", "", "Nothing to wire in this project.", ""]
            while not lines[i].startswith("### 7. Provenance"):
                i += 1
            continue
        if s == "AGENT WIRING":
            out += ["AGENT WIRING", "  Not needed: agents find a new rule through their Knowledge Context search; parking-lot bullets are found by the discipline search (`tag_prefixes=[\"sdlc:discipline\"]`)"]
            while not lines[i].strip().startswith("Unmapped discipline:"):
                i += 1
            i += 1
            continue
        out.append(lines[i])
        i += 1
    return out


class TestAudit1KnowsSdlcIngestsDrops:
    """Round 3: Audit 1 halts when a file has more than one fewer fence, bullet or row than upstream,
    and 0.7.2's sdlc-ingest drops some on purpose. Both Audit 1 texts must set them aside, with the
    numbers this computes from the supported release."""

    def test_the_stated_drop_matches_the_release(self, release: Path) -> None:
        lines = (release / _INGEST).read_text().split("\n")
        up, post = _structure(lines), _structure(_apply_ingest_drops(lines))
        assert tuple(a - b for a, b in zip(up, post)) == (2, 9, 1), (up, post)
        sentence = "a 0.7.2 output of that skill has two fenced blocks, nine bullets and one table row fewer than upstream"
        assert sentence in " ".join((_ROOT / "references" / "content-merge-audits.md").read_text().split())
        agent = " ".join((_ROOT / "agents" / "neuroloom-transformer.md").read_text().split())
        assert "`content-merge-audits.md` § \"Planned drops\"" in agent.split("### Audit 1: Structural Content-Loss", 1)[1][:1500]


# Audit 1's planned drops: the upstream lines pattern-mapping-rules.md removes whole on purpose, which
# content-merge-audits.md § "Planned drops" lists (installed path, opening words, sha16 at the supported tag).
# Step 6 of sdlc-ingest is a region, pinned by its heading in INGEST_REPLACED.
PLANNED_DROPS = [
    ("skills/sdlc-ingest/SKILL.md", "- Update the knowledge store's `README.md` to list new files", "2fdb515d7837268f"),
    ("skills/sdlc-ingest/SKILL.md", "- If new files are created, add them to the README's structure listing", "107591a06dea8ece"),
    ("skills/sdlc-ingest/SKILL.md", "| \"I'll wire to all agents\" |", "e6e376b6e8aeaad4"),
    ("skills/sdlc-audit/references/compliance-methodology.md", "- `provenance_log.md`", "30a7522058bf4293"),
]
# Every rule in pattern-mapping-rules.md that removes text, reviewed against the supported release: a table row
# whose replacement mentions dropping, removing, deleting or omitting (or is empty), and a prose line saying
# something "is dropped" or "are dropped". Keyed by the row's left cell, or the prose line up to that phrase,
# matched exactly. Each value is the regex for the upstream lines the rule applies to.
#
# WHOLE_DROPS remove whole lines: what they match upstream must be exactly their Audit 1 planned drops.
WHOLE_DROPS = {
    'a bare list item `- provenance_log.md` in an exclusion list': (r"^\s*- `?provenance_log\.md`?\s*$", {('skills/sdlc-audit/references/compliance-methodology.md', "- `provenance_log.md`")}),
    '`Update the knowledge store\'s README.md to list new files` / `add them to the README\'s structure listing and "Knowledge Categories" table`': (
        r"Update the knowledge store's `?README\.md`? to list new files|add them to the README's structure listing",
        {('skills/sdlc-ingest/SKILL.md', PLANNED_DROPS[0][1]), ('skills/sdlc-ingest/SKILL.md', PLANNED_DROPS[1][1])},
    ),
    "3. **Step 5's README bullets are dropped": (
        r"Update the knowledge store's `?README\.md`? to list new files|add them to the README's structure listing",
        {('skills/sdlc-ingest/SKILL.md', PLANNED_DROPS[0][1]), ('skills/sdlc-ingest/SKILL.md', PLANNED_DROPS[1][1])},
    ),
    '- the Red Flags row starting `| "I\'ll wire to all agents" |` is dropped': (r"^\s*\| \"I'll wire to all agents\" \|", {('skills/sdlc-ingest/SKILL.md', PLANNED_DROPS[2][1])}),
}
# PART_DROPS remove part of a line; REPLACES write a line in place of the one they match. Each pins the upstream
# lines it matches (path, sha16), so an upstream bullet such a rule would consume whole fails the gate.
PART_DROPS = {
    '`sdlc-migrate`: `provenance_log.md` in the list of project-specific files that must never be overwritten (also the `Current exclusions:` list of Step 0)': (r"`agent-context-map\.yaml`, `provenance_log\.md`", {('skills/sdlc-migrate/SKILL.md', "47a96489beddac46"), ('skills/sdlc-migrate/SKILL.md', "3d2ca31e877f2e62")}),
    "`sdlc-migrate`: `NOT knowledge/provenance_log.md; that's project-specific` after the `knowledge/README.md` copy entry": (r"NOT `?knowledge/provenance_log\.md`?; that's project-specific", {('skills/sdlc-migrate/SKILL.md', "81e64025c50bf62c")}),
    '`sdlc:knowledge` together with `sdlc:agent:<a>` (with or without a domain tag)': (r'tags=\[[^\]]*"sdlc:agent:', set()),  # project calls, not upstream text
    'a markdown link whose target is the map: `A map ([\\`knowledge/agent-context-map.yaml\\`](knowledge/agent-context-map.yaml)) names the structured YAML knowledge files each agent role should read before it works` (the link has no `[sdlc-root]/` prefix, and the target does not exist in a Neuroloom project)': (r"\]\(knowledge/agent-context-map\.yaml\)", set()),
    'a markdown link whose target is a relative `disciplines/…` or `knowledge/…` path with no `[sdlc-root]/` prefix (the file does not exist in a Neuroloom project): `([\\`disciplines/README.md\\`](disciplines/README.md))`': (r"\]\((?:\./|\.\./)*(?:disciplines|knowledge)/[^)]*\)", set()),
    "`knowledge store's README.md` (live reference to file-mode index)": (r"(?i)knowledge store's `?README\.md", {('skills/sdlc-ingest/SKILL.md', "2fdb515d7837268f")}),  # whole by WHOLE_DROPS there
    "`knowledge index` (bare, describing the knowledge layer's table of contents)": (r"(?i)\bknowledge index\b", set()),
    '`under the ## Parking Lot heading` / `under the Parking Lot heading` / `in the parking lot section` (markdown-structure reference to discipline file layout)': (r"(?i)under the `?(?:## )?Parking Lot`? heading|in the parking lot section", {("process/discipline_capture.md", "09a8bd662f041553")}),
    "- in the Integration section's line starting `- **Uses:** file reading, existing knowledge stores (for deduplication)`, the item `` `[sdlc-root]/knowledge/agent-context-map.yaml` (for wiring) `` is dropped": (r"`\[sdlc-root\]/knowledge/agent-context-map\.yaml` \(for wiring\)", {('skills/sdlc-ingest/SKILL.md', "1d0fd9348513b793")}),
}
REPLACES = {
    '`1. Read [sdlc-root]/knowledge/provenance_log.md` (select a record by status, e.g. `approved-for-ingest`)': (r"^\s*1\. Read `?\[sdlc-root\]/knowledge/provenance_log\.md`?\s*$", {('skills/sdlc-ingest/SKILL.md', "655661f0fbad64e3")}),
    '`**\\`[sdlc-root]/knowledge/[discipline]/README.md\\`** — updated structure listing`': (r"\*\*`\[sdlc-root\]/knowledge/\[discipline\]/README\.md`\*\* — updated structure listing", {('skills/sdlc-ingest/SKILL.md', "014d147718854c3b")}),
}
# Rows whose replacement names a removal verb only to explain the text it writes (a full tag list,
# or the article a query drops), not to drop upstream text.
NOT_DROPS = {
    "`Consult [sdlc-root]/knowledge/agent-context-map.yaml for where <X> live(s)` (with or without backticks around the path; `<X>` is a noun phrase such as `the project's standing principles`; fires before the generic `for <purpose>` row below)",
    "`update that entry's status to \\`ingested\\` and populate the ingestion fields` (also `update the selected provenance entry's status to \\`ingested\\``)",
    "`the user approves them to \\`approved-for-ingest\\`` (the approval step, which upstream does by editing the file)",
}
_REMOVES = re.compile(r"(?i)\b(drop\w*|remov\w*|delet\w*|omit\w*|strip\w*|leave out|left out|not kept)\b")
_PROSE_DROP = re.compile(r"(?i)\b(is|are|be|been|get|gets|got)\s+(dropped|removed|deleted|omitted|stripped|left out)\b")
_EMPTY_REPLACEMENT = ("", "(nothing)", "(none)", "-", "nothing", "none")


def _rule_line(rules: str, key: str) -> str:
    """The one line of pattern-mapping-rules.md a classified key names: a table row by its exact left cell, or a prose line by its start."""
    hits = [ln for ln in rules.splitlines()
            if (ln.strip().strip("|").split(" | ")[0].strip() == key if ln.startswith("|") else ln.strip().startswith(key))]
    assert len(hits) == 1, f"{len(hits)} lines of pattern-mapping-rules.md match {key[:60]!r}"
    return hits[0]


# sha16 of each classified rule's full line, so an edit to a reviewed row (its replacement included) fails
# until the row is reviewed and its class and pin updated.
RULE_PINS = {
    'a bare list item `- provenance_log.md` in an exclusion list': '8ceabb3fae65b7d8',
    '`Update the knowledge store\'s README.md to list new files` / `add them to the README\'s structure listing and "Knowledge Categories" table`': '23ad58c79c631949',
    "3. **Step 5's README bullets are dropped": '99fa61e382244810',
    '- the Red Flags row starting `| "I\'ll wire to all agents" |` is dropped': 'db99a75de0da9571',
    '`sdlc-migrate`: `provenance_log.md` in the list of project-specific files that must never be overwritten (also the `Current exclusions:` list of Step 0)': 'ac7e5d09e7117700',
    "`sdlc-migrate`: `NOT knowledge/provenance_log.md; that's project-specific` after the `knowledge/README.md` copy entry": '2189368006afe230',
    '`sdlc:knowledge` together with `sdlc:agent:<a>` (with or without a domain tag)': '569887649dcbbf8b',
    'a markdown link whose target is the map: `A map ([\\`knowledge/agent-context-map.yaml\\`](knowledge/agent-context-map.yaml)) names the structured YAML knowledge files each agent role should read before it works` (the link has no `[sdlc-root]/` prefix, and the target does not exist in a Neuroloom project)': 'ebac64517a3f584c',
    'a markdown link whose target is a relative `disciplines/…` or `knowledge/…` path with no `[sdlc-root]/` prefix (the file does not exist in a Neuroloom project): `([\\`disciplines/README.md\\`](disciplines/README.md))`': '9c462fc7969aca9b',
    "`knowledge store's README.md` (live reference to file-mode index)": '3b849fd04662e6af',
    "`knowledge index` (bare, describing the knowledge layer's table of contents)": '2682b95e2ddd70db',
    '`under the ## Parking Lot heading` / `under the Parking Lot heading` / `in the parking lot section` (markdown-structure reference to discipline file layout)': 'e87930a8d66f7bae',
    "- in the Integration section's line starting `- **Uses:** file reading, existing knowledge stores (for deduplication)`, the item `` `[sdlc-root]/knowledge/agent-context-map.yaml` (for wiring) `` is dropped": 'bb81cca0658ccf21',
    '`1. Read [sdlc-root]/knowledge/provenance_log.md` (select a record by status, e.g. `approved-for-ingest`)': '8152dae27ade80a3',
    '`**\\`[sdlc-root]/knowledge/[discipline]/README.md\\`** — updated structure listing`': '8f088c792a2ca284',
    "`Consult [sdlc-root]/knowledge/agent-context-map.yaml for where <X> live(s)` (with or without backticks around the path; `<X>` is a noun phrase such as `the project's standing principles`; fires before the generic `for <purpose>` row below)": '6ef2c53055100e17',
    "`update that entry's status to \\`ingested\\` and populate the ingestion fields` (also `update the selected provenance entry's status to \\`ingested\\``)": '2ee5589cdb4ebdad',
    '`the user approves them to \\`approved-for-ingest\\`` (the approval step, which upstream does by editing the file)': 'ded848bdcd8a1c96',
}


def _planned_drops_doc() -> str:
    cma = (_ROOT / "references" / "content-merge-audits.md").read_text()
    return " ".join(cma.split("**Planned drops", 1)[1].split("\n\n", 1)[0].split())


def _removing_rules(rules: str) -> list[str]:
    keys = []
    for ln in rules.splitlines():
        if ln.startswith("|"):
            if re.match(r"^\|[\s:|-]+\|\s*$", ln):
                continue
            cells = ln.strip().strip("|").split(" | ")
            rep = " | ".join(cells[1:]).strip()
            if len(cells) < 2 or _REMOVES.search(rep) or rep.strip(" |").lower() in _EMPTY_REPLACEMENT:
                keys.append(cells[0].strip())
        elif (m := _PROSE_DROP.search(ln)):
            keys.append(ln.strip()[: ln.strip().index(m.group(0)) + len(m.group(0))])
    return keys


def _matches(release: Path, rx: str) -> list[tuple[str, str, str]]:
    found = []
    for f in sorted(release.rglob("*.md")):
        rel = str(f.relative_to(release))
        if rel.startswith(_NOT_INSTALLED) or rel.startswith(lint._BARE_EXEMPT_FILES):
            continue
        found += [(rel, ln, _sha(ln)) for ln in f.read_text().split("\n") if re.search(rx, ln)]
    return found


def _planned_opening(rel: str, line: str) -> str:
    """The PLANNED_DROPS opening a line starts with, or the line itself when it is on no list."""
    return next((o for r, o, _h in PLANNED_DROPS if r == rel and line.strip().startswith(o)), line.strip()[:80])


class TestAudit1PlannedDrops073:
    """Round 2: Audit 1 allows one missing bullet for a project's own change, and a drop row used it up
    unseen. Audit 1 now subtracts a closed per-file list of planned drops, and every rule that removes
    text is classified here against the supported release."""

    def test_each_listed_line_is_upstreams_and_named_in_the_list(self, release: Path) -> None:
        doc = _planned_drops_doc()
        for rel, opening, sha in PLANNED_DROPS:
            n, line = _one_line(release, rel, opening)
            assert _sha(line) == sha, f"{rel}:{n} changed upstream ({_sha(line)}): re-review the planned drops"
            assert f"`{_installed(rel)}`" in doc, rel
            assert opening in doc, opening

    def test_every_rule_that_removes_text_is_classified(self) -> None:
        keys = _removing_rules(lint._rules())
        known = {**WHOLE_DROPS, **PART_DROPS, **REPLACES, **dict.fromkeys(NOT_DROPS)}
        unclassified = [k for k in keys if k not in known]
        assert not unclassified, f"rules that remove text, neither a planned drop nor reviewed as partial: {unclassified}"
        stale = [k for k in known if k not in keys]
        assert not stale, f"classified rules no longer in pattern-mapping-rules.md: {stale}"

    def test_each_classified_rule_is_pinned(self) -> None:
        rules = lint._rules()
        known = [*WHOLE_DROPS, *PART_DROPS, *REPLACES, *NOT_DROPS]
        assert sorted(RULE_PINS) == sorted(known), "RULE_PINS and the classified rules differ"
        changed = [k[:60] for k in known if _sha(_rule_line(rules, k)) != RULE_PINS[k]]
        assert not changed, f"classified rules edited since review (re-review each, then its class and pin): {changed}"

    def test_whole_line_drops_are_exactly_the_planned_ones(self, release: Path) -> None:
        planned = {(rel, o) for rel, o, _h in PLANNED_DROPS}
        reached = set()
        for key, (rx, targets) in WHOLE_DROPS.items():
            assert targets <= planned, (key, targets - planned)
            hit = {(rel, _planned_opening(rel, ln)) for rel, ln, _s in _matches(release, rx)}
            assert hit == targets, f"{key[:60]}: upstream lines it drops whole {hit} are not its planned drops {targets}"
            reached |= targets
        assert reached == planned, f"planned drops no rule removes: {planned - reached}"
        # The doc names exactly these lines (a quoted row name is not a listed line).
        doc = _planned_drops_doc()
        for key in WHOLE_DROPS:
            doc = doc.replace(key, "")
        spans = {s.strip() for s in re.findall(r"``(.+?)``|`([^`]+)`", doc) for s in s if s.strip().startswith(("- ", "| "))}
        assert spans == {o for _r, o, _h in PLANNED_DROPS}, spans

    def test_partial_drops_and_replacements_never_take_a_whole_line(self, release: Path) -> None:
        for key, (rx, pins) in {**PART_DROPS, **REPLACES}.items():
            hits = _matches(release, rx)
            assert {(rel, sha) for rel, _ln, sha in hits} == pins, f"{key[:60]}: matched upstream lines changed: {[(r, s, ln[:60]) for r, ln, s in hits]}"
            if key in REPLACES:
                continue
            for rel, ln, _sha16 in hits:
                if re.match(r"^\s*([-*]|\d+\.|\|) ", ln):
                    rest = re.sub(r"[\s\-*|`.,;:()>]", "", re.sub(rx, "", ln))
                    assert rest, f"{rel}: {key[:60]} would remove the whole line {ln.strip()[:80]}"



# ---- F5: the READMEs the extractor never sends ------------------------------------------------------

_EXTRACTOR = _ROOT / "skills" / "sdlc-port" / "scripts" / "extract_sdlc_knowledge.py"
_MAP_AND_LOG = {"knowledge/agent-context-map.yaml", "knowledge/provenance_log.md"}
_NO_READER_RE = re.compile(r"`((?:knowledge|disciplines)/(?:[\w-]+/)*(?:README\.md|[\w-]+\.d2))`")


@pytest.fixture(scope="module")
def kd(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """z-sdlc's knowledge/ and disciplines/ at the supported tag, exported with git archive."""
    out = tmp_path_factory.mktemp("zsdlc-kd")
    tar = subprocess.run(
        ["git", "-C", str(_UPSTREAM), "archive", _TAG, "knowledge", "disciplines"],
        capture_output=True, check=True, timeout=60,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(out, filter="data")
    return out


def _lifecycle_step_11_list_bullet() -> str:
    text = (_ROOT / "references" / "adapter-lifecycle.md").read_text()
    step11 = text.split("11. **Take the copies Neuroloom holds**", 1)[1].split("\n---\n", 1)[0]
    return step11.split("- **List**", 1)[1]


def _no_reader_list() -> set[str]:
    return set(_NO_READER_RE.findall(_lifecycle_step_11_list_bullet()))


def _extractor_named(kd: Path, tmp: Path) -> set[str]:
    out = tmp / "seed.json"
    subprocess.run(
        [sys.executable, str(_EXTRACTOR), "--upstream", "--no-manifest", "--knowledge-dir", str(kd / "knowledge"),
         "--disciplines-dir", str(kd / "disciplines"), "--version", _TAG.lstrip("v"), "--output", str(out)],
        capture_output=True, check=True, timeout=120,
    )
    named: set[str] = set()
    for f in sorted(tmp.glob("seed*.json")):
        for e in json.loads(f.read_text())["entries"]:
            root = "knowledge" if "sdlc:knowledge" in e["tags"] else "disciplines"
            named.add(f"{root}/{e['source_path']}")
    return named


def _upstream_files(kd: Path) -> set[str]:
    return {p.relative_to(kd).as_posix() for root in ("knowledge", "disciplines") for p in (kd / root).rglob("*") if p.is_file()}


def _slice(text: str, start: str, level: int) -> str:
    """The text under heading `start` up to the next heading of the same or a higher level."""
    body = text.split(f"\n{start}\n", 1)[1]
    cut = re.search(rf"\n#{{1,{level}}} ", body)
    return (body[: cut.start()] if cut else body).strip()


# Any README under knowledge/ or disciplines/, in any spelling of its path (`[sdlc-root]/`, `ops/sdlc/` or bare, a
# glob or a `[discipline]` placeholder), and the prose forms ("the knowledge store's README", "the README's
# structure listing").
_README_PATH = re.compile(r"(?:knowledge|disciplines)(?:/[\w*.\[\]-]+)*/README\.md")
_README_PROSE = re.compile(r"knowledge store's `?README|README's structure listing", re.IGNORECASE)
_SKILL_TREES = ("skills", "agents", "process", "templates", "playbooks")
_SKILL_FILES = ("CLAUDE-SDLC.md",)

# Every line at the tag that names one of those READMEs, with what it does. "read" lines go through
# docs/knowledge-routing.md (checked below); "other" lines list or copy a file, or are dropped or rewritten by a
# row, and read none. A line in neither list is a new reference: review it, then add it here.
README_LINES = [
    ("skills/sdlc-reflect/SKILL.md", "Read `[sdlc-root]/disciplines/README.md` for the full discipline list", "read"),
    ("skills/sdlc-reflect/SKILL.md", "New disciplines require the criteria in `[sdlc-root]/disciplines/README.md`", "read"),
    ("skills/sdlc-ingest/SKILL.md", "**`spec_relevant` tagging:**", "read"),
    ("skills/sdlc-migrate/SKILL.md", "**First migration introducing `spec_relevant`:**", "read"),
    ("skills/sdlc-initialize/SKILL.md", "**6d. Tag spec-relevant knowledge stores.**", "read"),
    ("skills/sdlc-ingest/SKILL.md", "- Update the knowledge store's `README.md` to list new files", "other"),
    ("skills/sdlc-ingest/SKILL.md", "- If new files are created, add them to the README's structure listing", "other"),
    ("skills/sdlc-ingest/SKILL.md", "4. **`[sdlc-root]/knowledge/[discipline]/README.md`**", "other"),
    ("skills/sdlc-migrate/SKILL.md", "| **Playbooks, examples, READMEs** |", "other"),
    ("skills/sdlc-migrate/SKILL.md", "- `knowledge/README.md` and each `knowledge/**/README.md`", "other"),
    ("skills/sdlc-initialize/SKILL.md", "[ ] ops/sdlc/knowledge/", "other"),
    ("skills/sdlc-initialize/SKILL.md", "[ ] All upstream READMEs copied", "other"),
]


def _upstream_lines(release: Path) -> Iterator[tuple[str, int, str]]:
    paths = [p for tree in _SKILL_TREES for p in sorted((release / tree).rglob("*.md"))]
    paths += [release / f for f in _SKILL_FILES if (release / f).is_file()]
    for p in paths:
        rel = p.relative_to(release).as_posix()
        if rel == "process/sdlc_changelog.md" or rel.startswith("process/changelog-archive/"):
            continue
        for n, line in enumerate(p.read_text().split("\n"), start=1):
            yield rel, n, line


def _readme_hits(lines: Iterable[tuple[str, int, str]]) -> list[tuple[str, int, str, str | None]]:
    """(file, line number, line, "read" | "other" | None) for each line that names a knowledge or discipline README."""
    hits = []
    for rel, n, line in lines:
        if _README_PATH.search(line) or _README_PROSE.search(line):
            kind = next((k for r, snippet, k in README_LINES if r == rel and snippet in line), None)
            hits.append((rel, n, line, kind))
    return hits


def _unaccounted(lines: Iterable[tuple[str, int, str]]) -> list[str]:
    return [f"{rel}:{n}" for rel, n, _l, kind in _readme_hits(lines) if kind is None]


class TestF5ReadmeReleaseGate:
    """The extractor sends no README, so a skill that reads one reads nothing in a Neuroloom project.
    0.7.2 moved the five reads z-sdlc 3.0.0 has to `docs/knowledge-routing.md`; this gate fails when
    z-sdlc adds a read, changes a text the doc copies, or adds a file no one accounts for."""

    # (a) every file is sent, the map or the log, or on the no-reader list.
    def test_every_file_is_sent_or_accounted_for(self, kd: Path, tmp_path: Path) -> None:
        sent = _extractor_named(kd, tmp_path)
        listed = _no_reader_list()
        assert listed, "step 11's List bullet names no file"
        assert not (sent & listed), f"sent and listed as unread: {sorted(sent & listed)}"
        unaccounted = _upstream_files(kd) - sent - listed - _MAP_AND_LOG
        assert not unaccounted, f"files the extractor skips and step 11 doesn't list: {sorted(unaccounted)}"
        gone = (listed | _MAP_AND_LOG) - _upstream_files(kd)
        assert not gone, f"listed but not in {_TAG}: {sorted(gone)}"

    # (b) each README read in the release names a section the doc carries, in any spelling of the path.
    def test_each_readme_read_names_a_section_the_doc_carries(self, release: Path) -> None:
        hits = _readme_hits(_upstream_lines(release))
        assert not [h for h in hits if h[3] is None], f"a README reference no row accounts for: {_unaccounted(_upstream_lines(release))}"
        used = {(rel, snippet) for rel, snippet, _k in README_LINES if any(h[0] == rel and snippet in h[2] for h in hits)}
        assert used == {(r, sn) for r, sn, _k in README_LINES}, "README_LINES names a line the release no longer has"
        reads = [h for h in hits if h[3] == "read"]
        assert len(reads) == 5, [(r, n) for r, n, _l, _k in reads]
        doc = lint._routing_doc()
        for rel, n, line, _k in reads:
            sections = re.findall(r'§\s*"([^"]+)"', line)
            if not sections:  # sdlc-reflect: "Read ... for the full discipline list if needed."
                assert "discipline list" in line, (rel, n)
                sections = ["The discipline list"]
            for name in sections:
                assert re.search(rf"\n#{{2,3}} {re.escape(name)}\n", doc), f"{rel}:{n} reads § {name!r}, which the routing doc lacks"

    def test_a_new_readme_read_in_any_spelling_or_tree_is_caught(self, release: Path) -> None:
        base = list(_upstream_lines(release))
        assert not _unaccounted(base)
        assert {rel.split("/")[0] for rel, _n, _l in base} >= {"skills", "agents", "process", "templates", "playbooks", "CLAUDE-SDLC.md"}
        mutations = (
            'Read `ops/sdlc/knowledge/README.md` § "X".',
            "See knowledge/README.md for X.",
            "Read disciplines/README.md.",
            "Check the knowledge store's README first.",
            "Read `[sdlc-root]/knowledge/architecture/README.md`.",
            "Every `knowledge/*/README.md` lists its files.",
        )
        for rel in ("skills/sdlc-plan/SKILL.md", "playbooks/example-playbook.md", "CLAUDE-SDLC.md", "agents/sdlc-reviewer.md"):
            for text in mutations:
                assert _unaccounted([*base, (rel, 9999, text)]) == [f"{rel}:9999"], (rel, text)

    def test_no_kept_sdlc_ingest_line_says_to_follow_the_targets_conventions(self, release: Path) -> None:
        for opening, _sha_ in INGEST_KEPT:
            _n, line = _one_line(release, _INGEST, opening)
            assert "conventions of the target" not in line and "existing conventions" not in line, opening

    # (c) the upstream text the doc condenses is pinned, whole sections, so a change anywhere in one fails.
    def test_the_upstream_sections_the_doc_carries_are_pinned(self, kd: Path) -> None:
        disc = (kd / "disciplines" / "README.md").read_text()
        creating = _slice(disc, "## Creating a New Discipline", 2)
        assert _sha(creating) == "c093419233db2922", f"'Creating a New Discipline' changed upstream ({_sha(creating)}): update the doc's section, then this hash"
        know = (kd / "knowledge" / "README.md").read_text()
        field = know.split("\n### `spec_relevant` Field\n", 1)[1].split("\n#### Tagging a project's stores", 1)[0].strip()
        assert _sha(field) == "c1d61d0c92b428fb", f"'spec_relevant Field' changed upstream ({_sha(field)}): update the doc's section, then this hash"
        tagging = _slice(know, "#### Tagging a project's stores", 4)
        assert _sha(tagging) == "60dc97833b87de25", f"'Tagging a project's stores' changed upstream ({_sha(tagging)}): update the doc's walkthrough, then this hash"

    # (d) the discipline list is the release's.
    def test_the_discipline_list_is_the_releases(self, kd: Path) -> None:
        upstream = {p.stem for p in (kd / "disciplines").glob("*.md")} - {"README"}
        body = lint._doc_section("## The discipline list")
        listed = set(re.findall(r"`([a-z]+(?:-[a-z]+)*)`", body))
        assert listed == upstream, (sorted(listed - upstream), sorted(upstream - listed))

    # (e) nothing reads the ten other unread files.
    def test_no_upstream_file_reads_the_ten_other_unread_files(self, release: Path, kd: Path) -> None:
        # The ten come from step 11's no-reader list, not from upstream: that is the list a handler acts on.
        others = sorted(_no_reader_list() - {"knowledge/README.md", "disciplines/README.md"})
        assert len(others) == 10, others
        assert set(others) <= _upstream_files(kd), sorted(set(others) - _upstream_files(kd))
        needles = [*others, "party-role-erd", "knowledge/*/README.md", "knowledge/**/README.md"]
        allowed = (  # copy-table and checklist lines: they list files to copy or to find installed, and read none
            ("skills/sdlc-migrate/SKILL.md", "| **Playbooks, examples, READMEs** |"),
            ("skills/sdlc-migrate/SKILL.md", "- `knowledge/README.md` and each `knowledge/**/README.md`"),
            ("skills/sdlc-initialize/SKILL.md", "[ ] ops/sdlc/knowledge/"),
            ("skills/sdlc-initialize/SKILL.md", "[ ] All upstream READMEs copied"),
        )
        hits = [
            f"{rel}:{n}" for rel, n, line in _upstream_lines(release)
            if any(x in line for x in needles) and not any(rel == r and line.lstrip().startswith(o) for r, o in allowed)
        ]
        assert not hits, f"a skill, agent or process doc now names a file that no seed or install path reaches: {hits}"


class TestPortChecksAgreeWithTheKeptSdlcMigrateLines:
    """/sdlc-port Stage 4d rejects `provenance_log` anywhere and a bare `agent-context-map.yaml` outside Check 6 step 4's
    closed list. Two lines on that list also name `provenance_log.md` (v3.0.0 sdlc-migrate :203 and :425), so keeping
    them verbatim failed Stage 4d. The provenance row drops that one item; the map mention stays, and its line is on the list."""

    OPENINGS = ("Source-to-project path mappings", "**Step 0 — Load exclusion list before any writes.**")

    def _kept_list(self) -> str:
        audit = _audit()
        return audit.split("4. All operations:", 1)[1].split("**Action on failure:**", 1)[0]

    def _transform(self, line: str) -> str:
        """The rules' row: drop `provenance_log.md` from the list of project-specific files (and Step 0's exclusions)."""
        return re.sub(r", `provenance_log\.md`", "", line)

    def _port_problems(self, line: str) -> list[str]:
        problems = []
        if "provenance_log" in line:
            problems.append("provenance")
        if "agent-context-map" in line and not any(line.startswith(o) for o in self.OPENINGS):
            problems.append("map")
        return problems

    def test_the_two_lines_pass_the_ports_checks_only_after_the_provenance_row(self, release: Path) -> None:
        kept = self._kept_list()
        rules = lint._rules()
        assert any(ln.startswith("| `sdlc-migrate`: `provenance_log.md` in the list of project-specific files") for ln in rules.splitlines())
        assert "drops the `provenance_log.md` item from the two lines that list it" in _audit()
        for opening in self.OPENINGS:
            assert opening.strip("*") in kept.replace("**", ""), opening  # on Check 6 step 4's list
            _n, line = _one_line(release, _MIGRATE, opening)
            assert "provenance_log.md" in line  # verbatim, Stage 4d's provenance check would reject it
            assert self._port_problems(line) == ["provenance"]
            assert self._port_problems(self._transform(line)) == [], opening
        assert "`provenance_log.md` item" in _flat_text(rules.split("`sdlc-migrate`'s map lines are exempt", 1)[1][:2500]) or "lose that one item" in (_ROOT / "agents" / "neuroloom-transformer.md").read_text()


def _flat_text(text: str) -> str:
    return " ".join(text.split())


class TestAgentTemplateLoadedFiles:
    """0.8.1: the agent template's Surfacing Learnings bullet says agents may "find loaded files unhelpful". No knowledge
    heading encloses it, so the contextual `loaded files` row never fired, and every agent built from the template kept
    the file wording (Sleeved's migration to v4.0.0). An exact-phrase row in the unscoped table rewrites it."""

    def test_the_phrase_is_upstreams_and_the_rules_rewrite_it(self, release: Path) -> None:
        text = (release / "templates" / "agent-template.md").read_text()
        line = next(ln for ln in text.split("\n") if "loaded files" in ln)
        assert line.startswith("- **Include a `knowledge_feedback` section in your handoff**") and text.count("loaded files") == 1
        heading = [ln for ln in text[: text.index(line)].split("\n") if ln.startswith("#")][-1]
        assert not any(k in heading for k in ("Knowledge", "Discipline", "Parking Lot", "Contradiction", "Staleness")), heading
        rules = (_ROOT / "references" / "pattern-mapping-rules.md").read_text()
        unscoped = rules.split("**Contextual file→entry substitutions", 1)[0]
        assert "| `find loaded files unhelpful` (" in unscoped and "| `find loaded memory entries unhelpful` |" in unscoped


class TestMigrate34UnderTheAdapter:
    """z-sdlc 4.0.1 has §3.4 skip steps 4 and 5 for every file the adapter took, but in a Neuroloom project the plugin's
    rows make those steps search memory (Sleeved's 4.0.0 install did). Each of the three lines has its exact row, and the
    adapter line's replacement says the steps search memory, so the section reads one way."""

    @staticmethod
    def _plain(text: str) -> str:
        return " ".join(text.replace("`", "").replace("\\", "").split())

    def test_each_line_has_its_exact_row(self, release: Path) -> None:
        rules = self._plain((_ROOT / "references" / "pattern-mapping-rules.md").read_text())
        for opening in (_MIGRATE_ADAPTER_34[0], "| Agent definitions |",
                        "- Cross-reference against newly added knowledge files",
                        "- Read each `[sdlc-root]/disciplines/*.md` parking lot (none the adapter took)",
                        "- Read each `[sdlc-root]/knowledge/**/*.yaml` that the project has customized (none the adapter took)"):
            _n, line = _one_line(release, _MIGRATE, opening)
            text = self._plain(line).removeprefix("- ")
            if text.startswith("Read each"):  # the rows name the parenthetical apart from the line it follows
                assert self._plain(text.replace(" (none the adapter took)", "")) in rules, text
                assert "the same with (none the adapter took) after" in rules
            else:
                assert text in rules, text

    def test_the_adapter_lines_replacement_says_the_steps_search_memory(self) -> None:
        rules = (_ROOT / "references" / "pattern-mapping-rules.md").read_text()
        row = next(ln for ln in rules.split("\n") if ln.startswith("| ``**Adapter delegation:** Under §3.3's condition"))
        replacement = re.findall(r"``(.+?)``", row)[-1]
        assert "Steps 4 and 5 search Neuroloom's memory" in replacement and "Skip steps 4 and 5" not in replacement
        # The plugin's searches filter by domain tag (docs/knowledge-routing.md § Domain Assignment): a new domain is found
        # only once an agent's search names it, which the wiring check and its two rewrite rows are for.
        assert "The knowledge-wiring check (the table's Agent definitions row, step 3's cross-reference) still runs" in replacement
        assert "agent-context-map" not in replacement.lower()  # so Check 6 step 4 has nothing to judge
        for row in [ln for ln in rules.split("\n") if ln.startswith(("| ``| Agent definitions |", "| ``- Cross-reference against"))]:
            replaced = re.findall(r"``(.+?)``", row)[-1]  # a row's last code span is its replacement
            assert "Knowledge Context` search doesn't name" in replaced and "adapter's delegation" not in replaced, row[:80]
        assert ("rows (z-sdlc 4.0.1 on) drop their closing `(Not for a file the adapter took.)` when the table-cell rows "
                "rewrite their path cells") in " ".join(rules.split())


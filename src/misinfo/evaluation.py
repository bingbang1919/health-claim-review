"""Measure the classifier against hand labels.

    misinfo eval-sample 15 --name run15-v1   draw sentences, write a labeling sheet
    (you fill in the sheet, blind to the classifier's answers)
    misinfo eval-import run15-v1             read the filled-in sheet
    misinfo classify 15 --sample run15-v1    ask the classifier about just those sentences
    misinfo eval-report run15-v1             compare
"""
from __future__ import annotations

import csv
import html
import random
import re
from dataclasses import dataclass
from pathlib import Path

from misinfo import db
from misinfo.classify.base import STANCES
from misinfo.config import PROJECT_ROOT
from misinfo.metrics import (OTHER, Case, Rate, claim_match, claim_match_by_confidence,
                             detection, stance_confusion, stance_match)
from misinfo.references import claim_codes, real_catalog_claims

EVAL_DIR = PROJECT_ROOT / "eval"          # labeling sheets; git-ignored (they quote posts)
HEALTH_WORDS = (r"vaccin|vax|jab|mrna|vaers|autism|measles|mmr|cancer|tumou?r|chemo|ivermectin"
                r"|fenbendazole|mebendazole|detox|cleanse|toxi|parasit|liver|kidney|fluorid|iodine"
                r"|cure|heal|disease|immun|virus|infect|drug|medic|doctor|pharma|supplement"
                r"|protocol|treat|carcino|poison")
STRATUM_HEALTH, STRATUM_OTHER = "health-words", "other"
DEFAULT_SIZES = {STRATUM_HEALTH: 50, STRATUM_OTHER: 30}
DEFAULT_SEED = 452
DEFAULT_LABELER = "rater-1"
SHEET_COLUMNS = ["item", "sentence", "post", "health_claim", "claim", "stance", "notes"]
YES, NO = {"y", "yes", "true", "1"}, {"n", "no", "false", "0"}
THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7)


def readable(text: str) -> str:
    """What a person sees: entities decoded, whitespace collapsed."""
    return " ".join(html.unescape(text).split())


def sheet_path(name: str) -> Path:
    return EVAL_DIR / f"{name}.csv"


# ---------------------------------------------------------------------
# Drawing a sample
# ---------------------------------------------------------------------

def stratify(rows: list[dict]) -> dict[str, list[dict]]:
    pattern = re.compile(HEALTH_WORDS, re.IGNORECASE)
    strata = {STRATUM_HEALTH: [], STRATUM_OTHER: []}
    for row in rows:
        key = STRATUM_HEALTH if pattern.search(html.unescape(row["sentence"])) else STRATUM_OTHER
        strata[key].append(row)
    return strata


def draw(strata: dict[str, list[dict]], sizes: dict[str, int], seed: int) -> list[tuple[dict, str]]:
    """Simple random sample within each stratum, then shuffled together so
    the labeler can't tell which stratum a sentence came from."""
    rng = random.Random(seed)
    picked = []
    for stratum, pool in strata.items():
        pool = sorted(pool, key=lambda r: r["segment_id"])     # same seed, same draw
        size = sizes[stratum]
        if size > len(pool):
            raise ValueError(f"stratum {stratum!r} has only {len(pool)} sentences, asked for {size}")
        picked += [(row, stratum) for row in rng.sample(pool, size)]
    rng.shuffle(picked)
    return picked


def create_sample(conn, run_id: int, name: str, sizes: dict[str, int] = DEFAULT_SIZES,
                  seed: int = DEFAULT_SEED) -> Path:
    if db.get_eval_sample(conn, name):
        raise ValueError(f"a sample named {name!r} already exists")
    rows = db.distinct_run_sentences(conn, run_id)
    if not rows:
        raise ValueError(f"run {run_id} has no sentences (run `misinfo segment {run_id}` first)")
    strata = stratify(rows)
    picked = draw(strata, sizes, seed)
    rules = {STRATUM_HEALTH: f"sentence matches /{HEALTH_WORDS}/i",
             STRATUM_OTHER: "every other distinct sentence"}
    sample_id = db.create_eval_sample(
        conn, name, run_id, seed,
        [(s, rules[s], len(strata[s])) for s in strata],
        [(i, row["segment_id"], stratum) for i, (row, stratum) in enumerate(picked, start=1)],
    )
    print(f"Sample {name!r} from run {run_id}: {len(rows)} distinct sentences")
    for s in strata:
        print(f"  {s}: drew {sizes[s]} of {len(strata[s])} "
              f"(each stands for {len(strata[s]) / sizes[s]:.1f} sentences)")
    return export_sheet(conn, sample_id, name)


def export_sheet(conn, sample_id: int, name: str) -> Path:
    path = sheet_path(name)
    path.parent.mkdir(exist_ok=True)
    # utf-8-sig: Excel and Numbers then read emoji and accents correctly.
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(SHEET_COLUMNS)
        for row in db.eval_items(conn, sample_id):
            writer.writerow([row["item"], readable(row["sentence"]), readable(row["post_text"]),
                             "", "", "", ""])
    print(f"Labeling sheet: {path.relative_to(PROJECT_ROOT)}")
    return path


# ---------------------------------------------------------------------
# Reading the labels back
# ---------------------------------------------------------------------

def stance_word(text: str) -> str:
    """Accept a clear short form: 'endorse' or 'Rebut' mean 'endorses' and 'rebuts'."""
    text = text.lower()
    matches = [s for s in STANCES if s.startswith(text)] if len(text) >= 3 else []
    return matches[0] if len(matches) == 1 else text


@dataclass(frozen=True)
class Label:
    is_health_claim: bool
    claim: str | None      # catalog slug or "other"
    stance: str | None
    notes: str | None


def parse_sheet(rows: list[dict], codes: dict[str, str]) -> tuple[dict[int, Label], list[str]]:
    """Check every row and collect ALL problems, so one pass fixes them all.
    codes maps slug -> code (V1...); either form, or 'other', is accepted."""
    by_code = {code.lower(): slug for slug, code in codes.items()}
    slugs = set(codes)
    labels: dict[int, Label] = {}
    errors: list[str] = []

    for line, row in enumerate(rows, start=2):           # line 1 is the header
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        where = f"row {line}"
        try:
            item = int(row.get("item", ""))
        except ValueError:
            errors.append(f"{where}: item {row.get('item')!r} is not a number")
            continue
        where = f"item {item}"
        if item in labels:
            errors.append(f"{where}: appears twice")
            continue

        answer = row.get("health_claim", "").lower()
        claim, stance = row.get("claim", ""), row.get("stance", "").lower()
        notes = row.get("notes") or None
        if not answer:
            if claim or stance:
                errors.append(f"{where}: claim or stance filled in but health_claim is empty")
            continue                                      # not labeled yet
        if answer in NO:
            if claim or stance:
                errors.append(f"{where}: leave claim and stance empty when it isn't a health claim")
                continue
            labels[item] = Label(False, None, None, notes)
            continue
        if answer not in YES:
            errors.append(f"{where}: health_claim {answer!r} should be y or n")
            continue

        slug = None
        if not claim:
            errors.append(f"{where}: a health claim needs a claim code (V1, C3, ...) or 'other'")
        elif claim.lower() == OTHER:
            slug = OTHER
        elif claim.lower() in by_code:
            slug = by_code[claim.lower()]
        elif claim in slugs:
            slug = claim
        else:
            errors.append(f"{where}: unknown claim {claim!r}")
        stance = stance_word(stance)
        if stance not in STANCES:
            errors.append(f"{where}: stance {stance!r} should be one of {', '.join(STANCES)}")
        if slug and stance in STANCES:
            labels[item] = Label(True, slug, stance, notes)
    return labels, errors


def import_labels(conn, name: str, path: Path | None = None,
                  labeler: str = DEFAULT_LABELER) -> bool:
    sample = db.get_eval_sample(conn, name)
    if sample is None:
        raise ValueError(f"no sample named {name!r}")
    path = Path(path) if path else sheet_path(name)
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    labels, errors = parse_sheet(rows, claim_codes(real_catalog_claims()))
    items = {row["item"]: row for row in db.eval_items(conn, sample["id"])}
    # Guard against a sheet whose rows were edited or belong to another sample.
    sentences = {int(r["item"]): (r.get("sentence") or "").strip() for r in rows
                 if (r.get("item") or "").strip().isdigit()}
    for item in labels:
        if item not in items:
            errors.append(f"item {item}: not in sample {name!r}")
        elif sentences.get(item) != readable(items[item]["sentence"]):
            errors.append(f"item {item}: sentence text differs from the sample's")
    if errors:
        print(f"Nothing imported. Fix these {len(errors)} problems and import again:")
        for error in errors:
            print(f"  {error}")
        return False

    with conn.transaction():
        for item, label in labels.items():
            db.upsert_gold_label(conn, items[item]["segment_id"], labeler, label.is_health_claim,
                                 label.claim, label.stance, label.notes)
    claims = sum(1 for l in labels.values() if l.is_health_claim)
    print(f"Imported {len(labels)} of {len(items)} labels by {labeler!r}: "
          f"{claims} health claims, {len(labels) - claims} not")
    if len(labels) < len(items):
        print(f"  {len(items) - len(labels)} items still unlabeled")
    return True


# ---------------------------------------------------------------------
# Comparing
# ---------------------------------------------------------------------

def pct(r: Rate) -> str:
    if r.value is None:
        return "   n/a          "
    lo, hi = r.interval()
    return f"{r.value:4.0%} ({lo:3.0%}–{hi:3.0%})"


def weighted(r: Rate) -> str:
    return "  n/a" if r.weighted is None else f"{r.weighted:5.0%}"


def print_report(conn, name: str, model: str, labeler: str = DEFAULT_LABELER,
                 show_disagreements: bool = True) -> None:
    sample = db.get_eval_sample(conn, name)
    if sample is None:
        print(f"No sample named {name!r}.")
        return
    rows = db.eval_comparison(conn, sample["id"], labeler, model)
    if not rows:
        print(f"No labels by {labeler!r} for sample {name!r} yet (misinfo eval-import {name}).")
        return
    missing = [r["item"] for r in rows if r["p_claim"] is None]
    if missing:
        print(f"{len(missing)} labeled sentences have no {model} answers yet: run\n"
              f"  misinfo classify {sample['run_id']} --sample {name}")
        return
    current = sorted(c["slug"] for c in db.catalog_options(conn, synthetic=False))
    stale = [r["item"] for r in rows if sorted(r["options"] or []) != current]
    if stale:
        print(f"Warning: {len(stale)} answers were given with a different catalog than the one "
              f"loaded now.\n  Redo them: misinfo classify {sample['run_id']} --sample {name} --redo\n")

    codes = claim_codes(real_catalog_claims())
    code = lambda slug: codes.get(slug, slug)  # noqa: E731
    cases = [Case(r["item"], r["sentence"], r["weight"], r["gold_claim"], r["gold_slug"],
                  r["gold_stance"], r["p_claim"], r["pred_slug"], r["p_slug"], r["pred_stance"])
             for r in rows]
    positives = sum(1 for c in cases if c.gold_claim)

    print(f"{model} vs. {labeler}'s labels, sample {name!r} (run {sample['run_id']})")
    for s in db.eval_strata(conn, sample["id"]):
        print(f"  {s['stratum']}: {s['drawn']} of {s['population']} sentences")
    print(f"  {len(cases)} labeled: {positives} health claims, {len(cases) - positives} not")
    print("  Percentages: this sample, with 95% interval; 'run' = weighted estimate for the whole run")

    print("\n1. Is it a health claim?  (Jev says yes when p ≥ cutoff)")
    print("  cutoff  TP  FP  FN  TN   sensitivity        specificity        precision (PPV)    "
          "  run: sens  spec   PPV")
    for t in THRESHOLDS:
        d = detection(cases, t)
        print(f"   {t:.2f}  {d['tp']:3} {d['fp']:3} {d['fn']:3} {d['tn']:3}   "
              f"{pct(d['sensitivity'])}  {pct(d['specificity'])}  {pct(d['precision'])}  "
              f"   {weighted(d['sensitivity'])} {weighted(d['specificity'])} {weighted(d['precision'])}")

    print(f"\n2. Which claim?  (the {positives} sentences you called health claims)")
    print(f"  same claim as you: {pct(claim_match(cases))}")
    for band, r in claim_match_by_confidence(cases):
        print(f"    when Jev's p {band}: {r.hits} of {r.total} right")

    print(f"\n3. Stance?  (same {positives} sentences)")
    print(f"  same stance as you: {pct(stance_match(cases))}")
    stances = list(STANCES)
    table = stance_confusion(cases, stances)
    print("  you \\ Jev  " + "".join(f"{s[:9]:>10}" for s in stances))
    for g in stances:
        print(f"  {g:<11}" + "".join(f"{table[g][p]:>10}" for p in stances))

    if not show_disagreements:
        return
    print("\n4. Disagreements (cutoff 0.50)")
    for c in cases:
        problems = []
        if (c.p_claim >= 0.5) != c.gold_claim:
            problems.append(f"health claim: you {'yes' if c.gold_claim else 'no'}, "
                            f"Jev p={c.p_claim:.2f}")
        if c.gold_claim and c.pred_slug != c.gold_slug:
            problems.append(f"claim: you {code(c.gold_slug)}, Jev {code(c.pred_slug)}"
                            + (f" (p={c.p_slug:.2f})" if c.p_slug is not None else ""))
        if c.gold_claim and c.pred_stance != c.gold_stance:
            problems.append(f"stance: you {c.gold_stance}, Jev {c.pred_stance}")
        if problems:
            text = readable(c.sentence)
            print(f"  #{c.item}: {text[:90]}{'…' if len(text) > 90 else ''}")
            for p in problems:
                print(f"       {p}")

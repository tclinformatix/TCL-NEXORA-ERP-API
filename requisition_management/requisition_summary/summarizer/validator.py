import re
from decimal import Decimal, InvalidOperation

from .facts import CATEGORY_LABELS

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_PREAMBLE = re.compile(r"^(here\s+is|here's|summary\s*:|sure\b|certainly\b)", re.IGNORECASE)
_STOPWORDS = {"for", "and", "the", "with", "of", "per", "bill", "item", "items"}
MAX_WORDS = 30


def _canon(token):
    try:
        return str(Decimal(token.replace(",", "")).normalize())
    except (InvalidOperation, ValueError):
        return None


def numbers_in(text):
    found = set()
    for token in _NUMBER.findall(text or ""):
        canon = _canon(token.rstrip(".,"))
        if canon is not None:
            found.add(canon)
    return found


_PAREN_NUMBER = re.compile(r"\(\s*(\d[\d,]*(?:\.\d+)?)\s*(?:/-)?\s*\)")
_WORD = re.compile(r"[A-Za-z]{4,}")
# Words a phrase may use in a purpose clause without them being in the input.
_PURPOSE_GLUE = {"used", "using", "work", "works", "site", "purpose", "month", "this", "that", "with", "from", "into"}


def _number_pattern(number):
    """'12,000' or '12000' -> a pattern matching either grouping."""
    integer, dot, fraction = number.replace(",", "").partition(".")
    grouped = ",?".join(re.escape(d) for d in integer)
    return rf"(?<![\d.,]){grouped}{re.escape(dot + fraction)}(?![\d])"


def _qty_with_unit(phrase, qty, unit):
    """'800 bag', '800 bags of', '800 50kg bag' — the unit within two words after the quantity."""
    pattern = rf"{_number_pattern(qty)}\s*(?:[\w.'-]+\s+){{0,2}}{re.escape(unit)}"
    return re.search(pattern, phrase, re.IGNORECASE) is not None


def _rate_units(phrase, rate):
    """Units written after the rate: '@ 65/cft' -> ['cft']."""
    return re.findall(rf"{_number_pattern(rate)}\s*/\s*([A-Za-z]+)", phrase)


def _stem(word):
    word = word.lower()
    for suffix in ("ing", "ies", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _mentions_purpose(phrase, fact):
    """At least one word that only the purpose contributes must survive into the phrase."""
    item_stems = {_stem(w) for w in _WORD.findall(f"{fact.item} {fact.unit}")}
    purpose_stems = {_stem(w) for w in _WORD.findall(fact.purpose) if w.lower() not in _PURPOSE_GLUE} - item_stems
    if not purpose_stems:
        return True  # the purpose only repeats the item name
    phrase_stems = {_stem(w) for w in _WORD.findall(phrase)}
    return bool(purpose_stems & phrase_stems)


def _ungrounded_purpose(phrase, fact):
    """Content words of a 'for …' clause that appear nowhere in the item, unit or purpose."""
    match = re.search(r"\bfor\b(.*)$", phrase, re.IGNORECASE)
    if not match:
        return []
    source = {_stem(w) for w in _WORD.findall(f"{fact.item} {fact.unit} {fact.purpose}")}
    words = [w for w in _WORD.findall(match.group(1)) if w.lower() not in _PURPOSE_GLUE]
    unknown = [w for w in words if _stem(w) not in source]
    if not fact.purpose:
        return unknown
    # Light paraphrase is fine; a clause that is mostly new words was invented.
    return unknown if words and len(unknown) / len(words) > 0.4 else []


def clean_phrase(text):
    text = re.sub(r"\s+", " ", (text or "").replace("\n", " ")).strip()
    return text.strip(" +;").strip('"').strip()


def check_phrase(fact, phrase):
    """
    Return a list of problems; empty means the phrase is safe to print.

    A phrase must carry the item's amount, its quantity and unit when it has one,
    something recognisable of the item, and no figure that isn't in the item's
    own input (so no totals, conversions or invented dates).
    """
    problems = []
    if not phrase:
        return ["empty phrase"]
    if _PREAMBLE.match(phrase):
        problems.append("remove the preamble")
    if len(phrase.split()) > MAX_WORDS:
        problems.append("too long")

    present = numbers_in(phrase)
    lowered = phrase.lower()
    # The amount must be the parenthesised figure, so it can't be confused with a
    # quantity or a number copied from the remarks.
    if _canon(fact.amount) not in {_canon(n) for n in _PAREN_NUMBER.findall(phrase)}:
        problems.append(f"amount must be written as ({fact.amount})")
    if fact.qty:
        if _canon(fact.qty) not in present:
            problems.append(f"quantity {fact.qty} is missing")
        elif fact.unit and not _qty_with_unit(phrase, fact.qty, fact.unit):
            problems.append(f"write the unit right after the quantity: {fact.qty} {fact.unit}")
    if fact.rate and fact.unit:
        wrong = [u for u in _rate_units(phrase, fact.rate) if not u.lower().startswith(fact.unit.lower()[:3])]
        if wrong:
            problems.append(f"the rate is per {fact.unit}, not per {wrong[0]}")

    item_words = [w for w in re.findall(r"[A-Za-z]{3,}", fact.item) if w.lower() not in _STOPWORDS]
    purpose_words = re.findall(r"[A-Za-z]{3,}", fact.purpose)
    # Catalogue names are often long or cryptic, so the purpose may stand in for them.
    anchors = {w.lower() for w in item_words + purpose_words}
    if anchors and not any(a in lowered for a in anchors):
        problems.append(f"item '{fact.item}' is not recognisable")

    if fact.purpose and not _mentions_purpose(phrase, fact):
        problems.append(f"{PURPOSE_MISSING}: {fact.purpose}")

    invented = _ungrounded_purpose(phrase, fact)
    if invented:
        problems.append(f"purpose words not in the input: {', '.join(invented)}" if fact.purpose else "there is no purpose; do not add one")

    allowed = {c for c in (_canon(fact.amount), _canon(fact.qty or "0"), _canon(fact.rate or "0")) if c}
    allowed |= numbers_in(fact.item) | numbers_in(fact.purpose) | numbers_in(fact.unit)
    stray = sorted(present - allowed)
    if stray:
        problems.append(f"figures not in the input: {', '.join(stray)}")

    if any(label.lower() + ":" in phrase.lower() for label in CATEGORY_LABELS.values()):
        problems.append("do not include the category name")
    return problems


PURPOSE_MISSING = "the purpose is missing"


def short_purpose(fact, limit=80):
    """The purpose without a repeat of the item name or trailing working-out, e.g.
    'House rent for Consultant Accommodation for Feb-2026(02nos*15,000/-=30,000/-)'
    -> 'Consultant Accommodation for Feb-2026'."""
    text = re.sub(r"\([^()]*[\d*=/][^()]*\)", " ", fact.purpose or "")
    if fact.item:
        text = re.sub(rf"^\s*{re.escape(fact.item)}\s*(?:for|of|-|:)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" ,;:-")
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    return text or (fact.purpose or "")[:limit]


def repair_phrase(fact, phrase, problems):
    """
    A phrase that is right in every figure but left out the purpose is completed in
    code instead of spending another model call on it (a whole retry on CPU).
    """
    if problems and all(p.startswith(PURPOSE_MISSING) for p in problems):
        repaired = f"{phrase.rstrip(' .')} for {short_purpose(fact)}"
        if not check_phrase(fact, repaired):
            return repaired
    return None


def tidy_phrase(fact, phrase):
    """Drop a 'for …' tail that only repeats the item on a line with no purpose."""
    if fact.purpose:
        return phrase
    match = re.search(r"\s+for\s+([^()]*)$", phrase, re.IGNORECASE)
    if match and not _ungrounded_purpose(phrase, fact):
        trimmed = phrase[: match.start()].rstrip(" ,")
        if not check_phrase(fact, trimmed):
            return trimmed
    return phrase


def render_template(fact):
    """Deterministic phrase used when the model can't produce a correct one."""
    name = fact.item or short_purpose(fact, 40) or "Item"
    if fact.qty:
        figures = f"{fact.qty} {fact.unit}".strip()
        if fact.rate:
            figures += f" @ {fact.rate}" + (f"/{fact.unit}" if fact.unit else "")
        phrase = f"{name} {figures} = ({fact.amount})"
    else:
        phrase = f"{name} ({fact.amount})"
    if fact.purpose and fact.item:
        phrase += f" for {short_purpose(fact)}"
    return phrase


def assemble(facts, phrases):
    """'Fuel: a + b; BOQ Item: c' — categories in facts order, which is the sheet order."""
    sections, order = {}, []
    for fact in facts:
        if fact.category not in sections:
            sections[fact.category] = []
            order.append(fact.category)
        sections[fact.category].append(phrases[fact.id])
    return "; ".join(
        f"{CATEGORY_LABELS.get(cat, cat)}: {' + '.join(sections[cat])}" for cat in order
    )

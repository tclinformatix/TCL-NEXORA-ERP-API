import re
from decimal import Decimal, InvalidOperation

from .facts import CATEGORY_LABELS, TRAILING_CONNECTOR, shorten

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_ELLIPSIS = re.compile(r"…|\.{2,}")
_PREAMBLE = re.compile(r"^(here\s+is|here's|summary\s*:|sure\b|certainly\b)", re.IGNORECASE)
_STOPWORDS = {"for", "and", "the", "with", "of", "per", "bill", "item", "items"}
MAX_WORDS = 30
# Each extra purpose or use a merged item has to name buys a few more words.
WORDS_PER_EXTRA_MENTION = 4
_PLACEHOLDER_WORDS = re.compile(r"\bN\s*/\s*A\b|\bnot\s+applicable\b", re.IGNORECASE)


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


def _same_unit(written, unit):
    """'Hr' is 'Hr.', 'ltr' is 'Ltr', 'bags' is 'bag'."""
    a, b = re.sub(r"[^a-z0-9]", "", written.lower()), re.sub(r"[^a-z0-9]", "", unit.lower())
    return bool(a and b) and (a.startswith(b[:3]) or b.startswith(a[:3]))


def _qty_with_unit(phrase, qty, unit):
    """'800 bag', '800 bags of', '800 50kg bag' — the unit within two words after the quantity."""
    pattern = rf"{_number_pattern(qty)}\s*(?:[\w.'-]+\s+){{0,2}}{re.escape(unit.rstrip('.'))}"
    return re.search(pattern, phrase, re.IGNORECASE) is not None


def _rate_units(phrase, rate):
    """Units written after the rate: '@ 65/cft' -> ['cft']."""
    return re.findall(rf"{_number_pattern(rate)}\s*/\s*([A-Za-z]+)", phrase)


_RATE_WRITTEN = re.compile(r"@\s*\(?\s*\d")
_AMOUNT_EQUATION = re.compile(r"=\s*\(\s*\d")
_NAME_GLUE = _PURPOSE_GLUE | {"item", "items", "piece", "pieces", "purchase", "bought"}


def _invented_name(phrase, fact):
    """
    With no real item the purpose is the only source for its name. Words naming the item
    (before the figures or the 'for' clause) that aren't in the purpose were borrowed —
    typically from an example.
    """
    if fact.item:
        return []
    head = re.split(r"[(@=]|\bfor\b", phrase, maxsplit=1, flags=re.IGNORECASE)[0]
    source = {_stem(w) for w in _WORD.findall(f"{fact.purpose} {fact.unit}")}
    return [w for w in _WORD.findall(head) if w.lower() not in _NAME_GLUE and _stem(w) not in source]


def _stem(word):
    word = word.lower()
    for suffix in ("ing", "ies", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _purposes(fact):
    return fact.purposes or ([fact.purpose] if fact.purpose else [])


def _missing_mentions(phrase, fact, texts):
    """
    Texts (purposes, or what an item was used for) with no word of their own in the
    phrase. Each has to leave a trace; one that only repeats the item name never counts
    as missing.
    """
    item_stems = {_stem(w) for w in _WORD.findall(f"{fact.item} {fact.unit}")}
    phrase_stems = {_stem(w) for w in _WORD.findall(phrase)}
    missing = []
    for purpose in texts:
        stems = {_stem(w) for w in _WORD.findall(purpose) if w.lower() not in _PURPOSE_GLUE} - item_stems
        if stems and not stems & phrase_stems:
            missing.append(purpose)
    return missing


def _ungrounded_purpose(phrase, fact):
    """Content words of a 'for …' clause that appear nowhere in the item, unit or purpose."""
    match = re.search(r"\bfor\b(.*)$", phrase, re.IGNORECASE)
    if not match:
        return []
    source = {_stem(w) for w in _WORD.findall(f"{fact.item} {fact.unit} {fact.purpose} {' '.join(fact.used_for)}")}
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
    mentions = len(_purposes(fact)) + len(fact.used_for)
    if len(phrase.split()) > MAX_WORDS + WORDS_PER_EXTRA_MENTION * max(0, mentions - 1):
        problems.append("too long")
    if _PLACEHOLDER_WORDS.search(phrase) and not _PLACEHOLDER_WORDS.search(f"{fact.item} {fact.purpose}"):
        problems.append("never write N/A or Not Applicable")
    if _ELLIPSIS.search(phrase):
        problems.append("write the phrase in full, without … or ...")
    elif TRAILING_CONNECTOR.search(phrase.rstrip(" .")):
        problems.append("the phrase stops mid-clause; finish it")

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
        wrong = [u for u in _rate_units(phrase, fact.rate) if not _same_unit(u, fact.unit)]
        if wrong:
            problems.append(f"the rate is per {fact.unit}, not per {wrong[0]}")
    elif fact.rate and _rate_units(phrase, fact.rate):
        problems.append(f"there is no unit; write the rate as @ {fact.rate}")
    if not fact.rate and _RATE_WRITTEN.search(phrase):
        problems.append("there is no rate; do not write @ with a number")
    if not fact.qty:
        if _AMOUNT_EQUATION.search(phrase):
            problems.append(f"there is no quantity; write only the amount ({fact.amount})")
        leading = _NUMBER.match(phrase)
        if leading and _canon(leading.group(0).rstrip(".,")) == _canon(fact.amount):
            problems.append(f"there is no quantity; the amount goes only in parentheses ({fact.amount})")

    if re.match(r"^\s*\(", phrase):
        problems.append("start with the item, not the amount")

    borrowed = _invented_name(phrase, fact)
    if borrowed:
        problems.append(f"name the item with words from the purpose, not: {', '.join(borrowed)}")

    item_words = [w for w in re.findall(r"[A-Za-z]{3,}", fact.item) if w.lower() not in _STOPWORDS]
    purpose_words = re.findall(r"[A-Za-z]{3,}", f"{fact.purpose} {' '.join(fact.used_for)}")
    # Catalogue names are often long or cryptic, so the purpose may stand in for them.
    anchors = {w.lower() for w in item_words + purpose_words}
    if anchors and not any(a in lowered for a in anchors):
        problems.append(f"item '{fact.item}' is not recognisable")

    missing = _missing_mentions(phrase, fact, _purposes(fact))
    if missing:
        problems.append(f"{PURPOSE_MISSING}: {'; '.join(missing)}")
    unnamed = _missing_mentions(phrase, fact, fact.used_for)
    if unnamed:
        problems.append(f"{USE_MISSING}: {', '.join(unnamed)}")

    invented = _ungrounded_purpose(phrase, fact)
    if invented:
        problems.append(f"purpose words not in the input: {', '.join(invented)}" if fact.purpose else "there is no purpose; do not add one")

    allowed = {c for c in (_canon(fact.amount), _canon(fact.qty or "0"), _canon(fact.rate or "0")) if c}
    allowed |= numbers_in(fact.item) | numbers_in(fact.purpose) | numbers_in(fact.unit) | numbers_in(" ".join(fact.used_for))
    stray = sorted(present - allowed)
    if stray:
        problems.append(f"figures not in the input: {', '.join(stray)}")

    if any(label.lower() + ":" in phrase.lower() for label in CATEGORY_LABELS.values()):
        problems.append("do not include the category name")
    return problems


PURPOSE_MISSING = "the purpose is missing"
USE_MISSING = "name everything it was used for"


def _join_naturally(parts):
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def _short_one(purpose, item, limit):
    text = re.sub(r"\([^()]*[\d*=/][^()]*\)", " ", purpose or "")
    # Working-out after an "=" ("Beam casting.= 31-8-26 =20ltr", "toll = 130 x 2 = 260/="); an "="
    # followed only by words ("= Visit for beam casting") is kept.
    text = re.sub(r"\s*\.?\s*=(?=[^=]*\d).*$", "", text)
    if item:
        text = re.sub(rf"^\s*{re.escape(item)}\s*(?:for|of|-|:)?\s*", "", text, flags=re.IGNORECASE)
    # The caller writes "for <purpose>"; remarks that already start with "for" would read "for for".
    text = re.sub(r"^\s*(?:for|purpose\s*:)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" ,;:-")
    return shorten(text or purpose, limit)


def short_purpose(fact, limit=80):
    """The purpose without a repeat of the item name or trailing working-out, e.g.
    'House rent for Consultant Accommodation for Feb-2026(02nos*15,000/-=30,000/-)'
    -> 'Consultant Accommodation for Feb-2026'. A merged item's purposes are each
    shortened to a share of the limit and joined: 'slab casting, plaster and lintel'.
    Always ends on a complete word, never an ellipsis."""
    purposes = _purposes(fact)
    if not purposes:
        return ""
    share = max(32, limit // len(purposes))
    parts = {}
    for purpose in purposes:
        text = _short_one(purpose, fact.item, share)
        if text:
            parts.setdefault(text.lower(), text)
    return _join_naturally(list(parts.values())) if parts else ""


def repair_phrase(fact, phrase, problems):
    """
    A phrase that is right in every figure but left out the purpose is completed in
    code instead of spending another model call on it (a whole retry on CPU).
    """
    if problems and all(p.startswith((PURPOSE_MISSING, USE_MISSING)) for p in problems):
        # A merged item may already carry some of its purposes; restate the clause whole.
        base = re.sub(r"\s+for\s+[^()]*$", "", phrase.rstrip(" ."), flags=re.IGNORECASE)
        repaired = f"{base} for {for_clause(fact)}"
        if not check_phrase(fact, repaired):
            return repaired
    return None


def tidy_phrase(fact, phrase):
    """Drop a 'for …' tail that only repeats the item on a line with no purpose."""
    if fact.purpose or fact.used_for:
        return phrase
    match = re.search(r"\s+for\s+([^()]*)$", phrase, re.IGNORECASE)
    if match and not _ungrounded_purpose(phrase, fact):
        trimmed = phrase[: match.start()].rstrip(" ,")
        if not check_phrase(fact, trimmed):
            return trimmed
    return phrase


def for_clause(fact, include_purpose=True):
    """'Excavator, Dump truck and Vibratory Roller, PR3 road work' — uses first, then purpose."""
    parts = []
    if fact.used_for:
        parts.append(_join_naturally(fact.used_for))
    if include_purpose and fact.purpose:
        parts.append(short_purpose(fact))
    return ", ".join(p for p in parts if p)


def render_template(fact):
    """Deterministic phrase used when the model can't produce a correct one."""
    # With no real item (a placeholder like "other"), the purpose is the name.
    name = fact.item or short_purpose(fact, 40) or "Item"
    if fact.qty:
        figures = f"{fact.qty} {fact.unit}".strip()
        if fact.rate:
            figures += f" @ {fact.rate}" + (f"/{fact.unit}" if fact.unit else "")
        phrase = f"{name} {figures} = ({fact.amount})"
    else:
        phrase = f"{name} ({fact.amount})"
    clause = for_clause(fact, include_purpose=bool(fact.item))
    if clause:
        phrase += f" for {clause}"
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

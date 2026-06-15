"""Currency-aware amount-in-words for cheque printing."""

from decimal import Decimal, ROUND_HALF_UP

from num2words import num2words

# currency code -> (major unit name, minor unit name)
CURRENCY_WORDS = {
    "BDT": ("Taka", "Paisa"),
    "USD": ("Dollars", "Cents"),
    "EUR": ("Euro", "Cents"),
    "GBP": ("Pounds", "Pence"),
    "INR": ("Rupees", "Paise"),
    "AUD": ("Dollars", "Cents"),
    "CAD": ("Dollars", "Cents"),
}


def amount_to_words(amount, currency_code="BDT"):
    """Return e.g. 'Taka Twelve Thousand Three Hundred Forty Five and Fifty Paisa Only'."""
    try:
        amt = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        amt = Decimal("0.00")

    total_minor = int((amt * 100).to_integral_value(rounding=ROUND_HALF_UP))
    major, minor = divmod(total_minor, 100)

    maj_name, min_name = CURRENCY_WORDS.get((currency_code or "").upper(), ("", ""))

    words = num2words(major, lang="en").title()
    out = f"{maj_name + ' ' if maj_name else ''}{words}"
    if minor:
        minor_words = num2words(minor, lang="en").title()
        out += f" and {minor_words}{(' ' + min_name) if min_name else ''}"
    out += " Only"
    return " ".join(out.split())

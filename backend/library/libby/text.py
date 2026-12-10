"""One cleaner for every piece of text that goes into SQL, a log row or a model prompt."""
import unicodedata

_NEWLINES = "\t\n\r"


def clean_text(text, *, newlines="keep", drop_format=False):
    """Drop control characters (Cc) and lone surrogates (Cs).

    Postgres rejects NUL and the DB driver cannot encode surrogates, so left in, either would fail a query
    or lose a log row. ``newlines="keep"`` leaves tab, LF and CR alone; ``"space"`` turns them into spaces.
    ``drop_format=True`` also drops format characters (Cf: bidi overrides, zero-width), for text shown on screen.
    """
    dropped = {"Cc", "Cs"} | ({"Cf"} if drop_format else set())
    out = []
    for char in text:
        if char in _NEWLINES:
            out.append(" " if newlines == "space" else char)
        elif unicodedata.category(char) not in dropped:
            out.append(char)
    return "".join(out)

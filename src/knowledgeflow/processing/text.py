"""Conservative text normalisation: tidy the text without changing its meaning."""

import re
import unicodedata

# PDF fonts often emit ligature code points. NFKC would also expand them, but it rewrites
# superscripts and symbols too (x² -> x2), which corrupts mathematical content.
_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"})
_HORIZONTAL_SPACE = re.compile(r"[^\S\n]+")
_SPACE_AROUND_NEWLINE = re.compile(r" ?\n ?")
_EXTRA_BLANK_LINES = re.compile(r"\n{3,}")


def normalise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
    text = unicodedata.normalize("NFC", text.translate(_LIGATURES))
    # Drop control characters, lone surrogates and soft hyphens. Other format characters stay:
    # zero-width joiners are meaningful in scripts such as Persian and Hindi.
    text = "".join(ch for ch in text if not _is_noise(ch))
    text = _HORIZONTAL_SPACE.sub(" ", text)
    text = _SPACE_AROUND_NEWLINE.sub("\n", text)
    return _EXTRA_BLANK_LINES.sub("\n\n", text).strip()


def _is_noise(ch: str) -> bool:
    if ch in "\n\t":
        return False
    return ch in "\u00ad\ufeff" or unicodedata.category(ch) in {"Cc", "Cs"}

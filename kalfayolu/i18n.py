"""English by default; set KALFAYOLU_LANG=tr for Turkish."""
import os


def lang() -> str:
    return "tr" if os.environ.get("KALFAYOLU_LANG", "").lower().startswith("tr") else "en"


def t(en: str, tr: str) -> str:
    return tr if lang() == "tr" else en

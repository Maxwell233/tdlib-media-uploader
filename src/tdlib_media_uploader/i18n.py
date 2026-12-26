"""Select the process language before constructing any UI or worker objects."""

_language = "zh_CN"


def select_language(preference: str, system_locale: str) -> str:
    global _language
    if preference not in ("zh_CN", "en"):
        preference = "zh_CN" if system_locale.lower().startswith("zh") else "en"
    _language = preference
    return _language


def language() -> str:
    return _language


def tr(source: str) -> str:
    """Translate only application literals, before interpolating user data."""
    if _language == "en":
        from .english import ENGLISH

        return ENGLISH.get(source, source)
    return source


def label(zh: str, en: str) -> str:
    return en if _language == "en" else zh

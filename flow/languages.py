"""The 25 languages Parakeet v3 recognises, and the honest state of language narrowing."""

CHOICES = (
    ("bg", "Български"), ("hr", "Hrvatski"), ("cs", "Čeština"),
    ("da", "Dansk"), ("nl", "Nederlands"), ("en", "English"),
    ("et", "Eesti"), ("fi", "Suomi"), ("fr", "Français"),
    ("de", "Deutsch"), ("el", "Ελληνικά"), ("hu", "Magyar"),
    ("it", "Italiano"), ("lv", "Latviešu"), ("lt", "Lietuvių"),
    ("mt", "Malti"), ("pl", "Polski"), ("pt", "Português"),
    ("ro", "Română"), ("sk", "Slovenčina"), ("sl", "Slovenščina"),
    ("es", "Español"), ("sv", "Svenska"), ("uk", "Українська"),
    ("ru", "Русский"),
)
CODES = tuple(code for code, _name in CHOICES)
NARROWS_DETECTION = False
NARROWING_NOTE = "Your answer is saved, but it doesn't narrow detection yet."
UNSUPPORTED_NOTE = "For Hindi speech, choose English & Hindi (Qwen3) or Hindi (Koyal) in Settings → Speech."

"""Revision engine. CONTEXT_CHARS = None means no limit on the text sent to the AI
(set a number in Settings only if your model has a small context window)."""
CONTEXT_CHARS = None


def cut(text, n=None):
    """Return text unchanged unless a context limit is set."""
    lim = CONTEXT_CHARS
    return text if not lim else text[:lim]

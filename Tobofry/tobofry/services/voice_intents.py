"""Turns what you say into an action for Tobofry (offline rules first; your AI provider for anything else).

parse("accept it") -> Intent("accept")
parse("change it to reduce") -> Intent("edit", text="reduce")
parse("other words for mitigate") -> Intent("alternatives", text="mitigate")
parse("use the second one") -> Intent("choose", number=2)
parse("open references") -> Intent("open", text="references")
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

NUMBERS = {"one": 1, "first": 1, "1": 1, "two": 2, "second": 2, "2": 2, "to": 2, "too": 2, "three": 3, "third": 3,
           "3": 3, "four": 4, "fourth": 4, "for": 4, "4": 4, "five": 5, "fifth": 5, "5": 5, "six": 6, "sixth": 6,
           "6": 6, "seven": 7, "seventh": 7, "eight": 8, "eighth": 8, "nine": 9, "ninth": 9, "ten": 10, "tenth": 10,
           "last": -1}

# pages you can open by voice: spoken words -> page key in the main window
PAGES = {
    "home": "home", "dashboard": "home", "start page": "home",
    "document": "document", "manuscript": "document", "paper": "document", "my paper": "document",
    "review": "review", "reviewing": "review", "review screen": "review",
    "library": "pdflib", "pdf library": "pdflib", "pdfs": "pdflib", "file library": "pdflib",
    "files": "backstage", "file": "backstage", "file menu": "backstage", "recent files": "backstage",
    "references": "references", "reference": "references", "citations": "references", "bibliography": "references",
    "literature": "literature", "literature search": "literature", "search": "literature", "papers": "literature",
    "language": "language", "language editor": "language", "grammar": "language", "dictionary": "language",
    "journal": "journals", "journals": "journals", "submission": "journals", "journal submission": "journals",
    "settings": "settings", "options": "settings", "preferences": "settings",
    "plagiarism": "plagiarism", "similarity": "plagiarism", "plagiarism check": "plagiarism",
    "statistics": "data", "stats": "data", "data": "data", "data analysis": "data",
    "figures": "figures", "figure": "figures", "tables": "figures",
    "projects": "projects", "project": "projects",
    "workflow": "workflow", "revision": "workflow", "revision workflow": "workflow",
    "systematic review": "systematic", "prisma": "systematic",
    "writing": "writing", "writing studio": "writing", "studio": "studio",
    "assistant": "assistant", "chat": "assistant", "ai": "assistant",
    "presentation": "presentation", "slides": "presentation",
    "integrity": "integrity", "compare": "compare", "comparison": "compare", "monitor": "monitor",
    "live monitor": "monitor", "connectors": "connectors", "lab": "lab", "lab notebook": "lab",
    "collaboration": "collab", "co-authors": "collab", "editorial": "editorial",
}


@dataclass
class Intent:
    action: str
    text: str = ""
    number: int = 0
    heard: str = ""
    extra: dict = field(default_factory=dict)


def _clean(s):
    s = s.lower().strip()
    s = re.sub(r"[^\w\s'\-]", " ", s)
    s = re.sub(r"\b(please|kindly|can you|could you|would you|will you|okay so|um+|uh+|hey|now|just)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def strip_wake(heard, wake_words):
    """'computer accept it' -> (True, 'accept it'); 'accept it' -> (False, 'accept it')."""
    h = " " + heard.lower().strip() + " "
    for w in sorted(wake_words, key=len, reverse=True):
        w = w.lower().strip()
        if not w:
            continue
        m = re.search(r"\b(hey |ok |okay )?" + re.escape(w) + r"\b[ ,]*", h)
        if m:
            return True, (h[:m.start()] + " " + h[m.end():]).strip()
    return False, heard.strip()


# (pattern, action, group-for-text) - checked in order, first match wins
RULES = [
    (r"^(stop|cancel|never mind|nevermind|quiet|shut up|be quiet|stop talking|silence)$", "stop", None),
    (r"^(stop listening|go to sleep|sleep|mute( the)? (mic|microphone)|turn off (the )?(mic|microphone|voice))$",
     "sleep", None),
    (r"^(what can i say|help|voice help|what are the commands|commands|what can you do)$", "help", None),
    (r"^(repeat( that)?|say (that|it) again|again|pardon|what did you say|come again)$", "repeat", None),
    (r"^(undo|undo (that|it|the last( one)?)|take (that|it) back)$", "undo", None),
    # editing with your own words
    (r"^(?:change|replace|correct|edit|make) (?:it|this|that|the word|the sentence|the suggestion)? ?(?:to|with|into|as) (.+)$",
     "edit", 1),
    (r"^(?:say|write|use|type|put) (.+?) instead$", "edit", 1),
    (r"^(?:rewrite|write) (?:it|this|the sentence) as (.+)$", "edit", 1),
    (r"^(edit|edit it|edit this|edit the sentence|let me edit|i will edit|change it|modify it)$", "edit_open", None),
    # choosing an alternative from a list that was read out
    (r"^(?:use|take|choose|pick|select|go with|i want|apply) (?:the |number |option )?(first|second|third|fourth|fifth|"
     r"sixth|seventh|eighth|ninth|tenth|last|one|two|three|four|five|six|seven|eight|nine|ten|\d+)(?: one| option| word)?$",
     "choose", 1),
    (r"^(?:number|option) (one|two|three|four|five|six|seven|eight|nine|ten|\d+)$", "choose", 1),
    # decisions
    (r"^(accept all|approve all|accept everything|accept all (?:of )?(?:the )?(?:easy|simple|word|spelling|grammar) "
     r"(?:fixes|suggestions|changes|ones)?(?: in this sentence)?|fix all(?: the)? (?:spelling|typos|mistakes))$",
     "accept_all", None),
    (r"^(accept|accept it|accept this|accept that|accepted|approve|approve it|approved|yes|yeah|yep|yup|ok|okay|"
     r"correct|right|fine|good|that'?s good|that'?s fine|that'?s right|do it|go ahead|apply|apply it|keep it|"
     r"sounds good|perfect|agree|i agree|cite it|add it|add the citation|insert it|insert the citation|"
     r"add this study|use it|use this)$", "accept", None),
    (r"^(reject|reject it|reject this|rejected|no|nope|skip|skip it|skip this|ignore|ignore it|ignore this|"
     r"don'?t change|don'?t|leave it|leave it as it is|keep (?:it )?(?:as it is|mine|original|my text)|"
     r"not this|not that|discard|wrong|that'?s wrong|disagree)$", "reject", None),
    # moving
    (r"^(next|next one|next suggestion|move on|go on|continue|carry on|forward|go forward)$", "next", None),
    (r"^(next sentence|skip (?:this |the )?sentence|go to (?:the )?next sentence)$", "next_sentence", None),
    (r"^(previous|previous one|back|go back|last one|before|earlier)$", "previous", None),
    (r"^(previous sentence|go to (?:the )?previous sentence|back one sentence)$", "previous_sentence", None),
    (r"^(?:start|begin|restart|start over|start (?:the )?review(?:ing)?|review (?:my |the )?(?:paper|manuscript|"
     r"document)|start from (?:the )?beginning)$", "start", None),
    (r"^(finish|finish and save|save|save it|i'?m done|done|that'?s all|end (?:the )?review|save (?:the )?changes|"
     r"finish (?:the )?review)$", "finish", None),
    # reading aloud
    (r"^(?:read|read out|read aloud|say|tell me) (?:the |this |my )?(sentence|paragraph|suggestion|change|word|it|this|"
     r"that|abstract|findings|results|study|summary|reason|why)$", "read", 1),
    (r"^(read|read it|read that|read this|read out|read aloud|what does it say|what is it|what'?s the suggestion|"
     r"what is the suggestion|what'?s wrong|what is wrong)$", "read", None),
    (r"^(why|why (?:is|was) (?:it|this|that) (?:wrong|changed|suggested)|explain|explain (?:it|this|that|why))$",
     "read", None),
    # words
    (r"^(?:other words|alternatives?|alternative words|synonyms?|another word|different word|better word|similar words)"
     r"(?: for| to)? ?(.*)$", "alternatives", 1),
    (r"^(?:suggest|give me|find|what are|any) (?:some |an? )?(?:other words|alternatives?|alternative words|synonyms?|"
     r"another word|better words?)(?: for| to)? ?(.*)$", "alternatives", 1),
    (r"^(?:what does|what is the meaning of|meaning of|define|definition of|what is|what'?s) (.+?)(?: mean)?$",
     "define", 1),
    (r"^(?:spell|how do you spell|how to spell) (.+)$", "spell", 1),
    # sentence level and research
    (r"^(clearer|make it clearer|make (?:it|this|the sentence) (?:clearer|better|simpler|shorter)|improve (?:it|this|the "
     r"sentence)|rewrite (?:it|this|the sentence)|rephrase(?: it| this)?|simplify(?: it| this)?|clarity)$",
     "clarity", None),
    (r"^(?:any |find |search (?:for )?|show |get |check |look for |are there (?:any )?|what are the )?(?:new |latest |"
     r"recent |updated )?(?:findings|discoveries|research|studies|papers|literature|evidence|citations?|references?|"
     r"updates)(?: on| about| for)?(?: this| it| the sentence| this sentence| this topic)?$", "research", None),
    (r"^(is (?:this|it|that) (?:outdated|out of date|still true|correct|up to date|current)|check (?:if )?(?:this|it) is "
     r"(?:outdated|up to date|still true))$", "research", None),
    (r"^(next study|next paper|another study|another paper|next finding|more studies)$", "next_study", None),
    # app
    (r"^(?:open|go to|show|show me|take me to|switch to|navigate to) (?:the )?(.+?)(?: page| screen| tab| window)?$",
     "open", 1),
    (r"^(start listening|wake up|listen|turn on (?:the )?(?:mic|microphone|voice))$", "wake", None),
]
RULES = [(re.compile(p), a, g) for p, a, g in RULES]


def parse(heard: str) -> Intent:
    """An action for what you said, or Intent('chat') when it is not a known command."""
    raw = heard.strip()
    s = _clean(raw)
    if not s:
        return Intent("none", heard=raw)
    for rx, action, group in RULES:
        m = rx.match(s)
        if not m:
            continue
        text = (m.group(group) or "").strip() if group else ""
        if action == "choose":
            return Intent("choose", number=NUMBERS.get(text, int(text) if text.isdigit() else 1), heard=raw)
        if action == "open":
            key = PAGES.get(text) or PAGES.get(text.split()[-1] if text else "", "")
            if not key:
                return Intent("chat", text=raw, heard=raw)
            return Intent("open", text=key, heard=raw)
        if action == "define" and (len(text.split()) > 3 or text.startswith(("the ", "a ", "an "))):
            return Intent("chat", text=raw, heard=raw)       # a question, not a word to look up
        if action == "edit":
            text = _original_words(raw, text)
        if action == "read" and text in ("it", "this", "that"):
            text = ""
        if action == "alternatives":
            text = re.sub(r"^(the word |word |this word |it|this|that)$", "", text).strip()
        return Intent(action, text=text, heard=raw)
    return Intent("chat", text=raw, heard=raw)


def _original_words(raw, cleaned):
    """Keep the speaker's own words for an edit (case and punctuation as recognised)."""
    m = re.search(re.escape(cleaned.split()[0]) if cleaned else r"$", raw, re.I)
    out = raw[m.start():] if m else cleaned
    out = re.sub(r"\s+instead\s*[.!]?$", "", out, flags=re.I).strip()
    return out


HELP = ("You can say: accept, reject or skip; next and back; read it; why; change it to, followed by your words; "
        "other words for, followed by a word, then use the second one; make it clearer; any new findings, then read "
        "the abstract, and cite it; accept all easy fixes; undo; finish and save; open references, library or settings; "
        "stop. Start with the wake word, or turn on review by voice to talk without it.")


def ai_prompt(heard, context):
    """System and user messages for free talk: the AI answers and may pick one action."""
    system = ("You are Tobofry's voice assistant inside a manuscript-editing app. Reply in at most three short spoken "
              "sentences (no lists, no markdown). If the user asks to do something the app can do, set action to one "
              "of: accept, reject, next, previous, edit (with text = the new wording), alternatives (text = word), "
              "define (text = word), clarity, research, read, finish, open (text = one of: " +
              ", ".join(sorted(set(PAGES.values()))) + "), none. Never invent studies or citations. JSON only.")
    user = (f"User said: {heard}\nCurrent screen: {context.get('screen', '')}\n"
            f"Current sentence: {context.get('sentence', '')[:800]}\nCurrent suggestion: {context.get('suggestion', '')[:400]}\n"
            'Return {"say": "...", "action": "...", "text": "..."}')
    return system, user

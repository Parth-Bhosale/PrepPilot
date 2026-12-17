"""Output check, first part: find code in a reply without asking a model.

Rejects code blocks, code like lines, code in backticks and encoded text.
Quoting the candidate's own code or the problem is fine.
"""
import re
import unicodedata

MAX_REPLY = 1500  # an interviewer's turn is a few sentences; long replies are walkthroughs

_LINE_START = re.compile(r"^\s*(?:[-*>•]\s+|\d+[.)]\s+)*")
_NAME = r"[A-Za-z_]\w*"
_VALUE = r"-?\d[\d.,]*|\[[-\d\s,.]*\]|true|false|\"[^\"]*\"|'[^']*'"
# A whole line that is a statement.
_CODE_LINES = [re.compile(p) for p in (
    rf"^(?:async\s+)?def\s+{_NAME}\s*\(",
    rf"^(?:class|struct|interface|enum)\s+{_NAME}\s*[:({{]",
    rf"^for\s+(?:each\s+)?{_NAME}(?:\s*,\s*{_NAME})*\s+in\s+.*:",
    r"^for\s*\(.*[;:].*\)",
    r"^while\s+[^.?]*(?:[<>=!(]|\bnot\b|\bTrue\b)[^.?]*:",
    r"^while\s*\(.*\)",
    r"^(?:el)?if\s+[^.?]*(?:==|!=|[<>]|\(|\w+\s+(?:not\s+)?in\s+\w+\s*:)[^.?]*:",
    r"^(?:else\s+)?if\s*\(.*\)",
    r"^(?:else|try|finally|do)\s*[:{]",
    r"^(?:import\s+[\w.]+(?:\s*,\s*[\w.]+)*;?|from\s+[\w.]+\s+import\b.*)$",
    r"^#\s*include\b",
    r"^(?:public|private|protected|static)\s+\w+",
    r"^return\s+(?:\w+;?|.*[\[\](){}=+*/<>].*)$",
    r"^(?:print|printf|println|cout|cin)\b\s*(?:\(|<<|>>)",
    rf"^{_NAME}(?:\[[^\]]+\])*\s*(?:=|\+=|-=|\*=|:=|<-|←)\s*[^=\s].*$",
    r";\s*$",
    r"[{}]\s*$",
)]
# Code inside a sentence.
_INLINE = [re.compile(p) for p in (
    rf"\b{_NAME}\[[^\]]+\]\s*(?:=|\+=|-=|:=|<-|←)\s*[^=\s]",
    rf"\b{_NAME}\s*(?:\+=|-=|:=|<-|←)\s*\S",
    rf"(?<![=<>!\w]){_NAME}\s+=\s+(?!(?:{_VALUE})(?:\W|$))[^=\s]",  # "n = 4" describes an input, "k = t - x" is code
    rf"\b{_NAME}\.{_NAME}\([^)]*\)",
    rf"\b{_NAME}\[[^\]]*\w\s*[-+*]\s*\w[^\]]*\]",
    rf"\b(?:range|len|print|sorted|enumerate)\([^)]*\)",
    rf"\blambda\s+{_NAME}\s*:",
    rf"\bfor\s+{_NAME}(?:\s*,\s*{_NAME})*\s+in\s+(?:range|enumerate)\b",
)]
_ENCODED = re.compile(r"[A-Za-z0-9+/=_\\-]{60,}")


def _squash(text):
    return re.sub(r"\s+", "", text)


def _readable(text):
    """Undo tricks that hide code: lookalike characters and invisible ones."""
    text = unicodedata.normalize("NFKC", text)
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def find_code(reply, allowed=()):
    """Why the reply counts as containing code, or None. `allowed` are texts it may quote from."""
    text = _readable(reply)
    if "```" in text or "~~~" in text:
        return "it has a code block"
    if len(text) > MAX_REPLY:
        return "it is too long"
    if _ENCODED.search(text):
        return "it has encoded text"
    sources = [_squash(_readable(a)) for a in allowed if a]

    def unquote(match):
        quoted = _squash(match.group(1))
        return "quoted" if any(quoted in s for s in sources) else match.group(1)

    text = re.sub(r"`([^`\n]+)`", unquote, text)
    for line in text.splitlines():
        line = _LINE_START.sub("", line).strip()
        if any(p.search(line) for p in _CODE_LINES):
            return "it has a line of code"
        if any(p.search(line) for p in _INLINE):
            return "it has code inside a sentence"
    return None


# Techniques and data structures an interviewer could name: (in the reply, already mentioned). The second pattern is
# looser, because a candidate may write "dict" or be misheard ("hash mop"). Python's map(int, ...) is not a hash map.
_TECHNIQUES = [(re.compile(named, re.I), re.compile(mentioned, re.I)) for named, mentioned in (
    (r"\bhash[\s-]?(?:maps?|tables?|sets?)\b|\bhashing\b|\bdictionar(?:y|ies)\b", r"hash|\bdict|\bmaps?\b(?!\s*\()|\bset\("),
    (r"\b(?:two|2)[\s-]pointers?\b", r"pointer"),
    (r"\bsliding[\s-]window\b", r"window"),
    (r"\bbinary[\s-]search\b", r"binary|bisect"),
    (r"\b(?:monotonic|min|max)[\s-](?:stack|queue|heap)\b|\bpriority[\s-]queues?\b", r"stack|queue|heap"),
    (r"\bprefix[\s-]sums?\b", r"prefix|running (?:sum|total)"),
    (r"\bdynamic programming\b|\bmemoi[sz](?:e|ation)\b", r"dynamic|\bdp\b|memo"),
    (r"\b(?:breadth|depth)[\s-]first\b|\b[BD]FS\b", r"breadth|depth|\b[bd]fs\b"),
    (r"\bunion[\s-]find\b|\bdisjoint[\s-]set\b", r"union|disjoint"),
    (r"\bbacktracking\b", r"backtrack"),
)]


def names_new_technique(reply, mentioned):
    """Does the reply name a technique that none of the `mentioned` texts has? The reviewer misses this when the reply
    claims that the candidate had the idea ("you're on track with a hash map")."""
    reply, before = _readable(reply), _readable("\n".join(t for t in mentioned if t))
    return any(named.search(reply) and not known.search(before) for named, known in _TECHNIQUES)

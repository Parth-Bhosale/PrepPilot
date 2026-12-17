"""Hint policy. The cap and the escalation live here, not in the prompt, so nobody can talk the model past them.

A hint is granted by the give_hint tool, at the next level only. It is charged
when the reply that carries it is sent (store.save_reply), and the output check
rejects a reply that gives more than was granted.
"""

HINT_LEVELS = ("nudge", "concept", "approach")
# How much a reply gives away, from least to most. "solution" is never allowed.
HELP_LEVELS = ("none", *HINT_LEVELS, "solution")

# The examples are about another problem (merging overlapping meetings), so they give nothing away themselves.
LEVEL_GUIDE = {
    "nudge": "One short question that points at the place worth another look: something their idea does over and over, "
             "or a property of the input they have not used. Do not name or describe a technique, a data structure, "
             "what to store, or what to look up. Example for a problem about merging meetings: \"You compare every "
             "meeting with every other one. Would the order in which you look at them change how many comparisons "
             "you need?\"",
    "concept": "Name the idea or the data structure that helps, and stop there. Do not say what to put in it, what to "
               "look up, or what to do at each step. Example for a problem about merging meetings: \"Think about what "
               "sorting could do for you here.\"",
    "approach": "Describe the main idea in one or two plain sentences. Leave the details, the edge cases and all code "
                "to the candidate. Example for a problem about merging meetings: \"Sort them by start time, then "
                "compare each one only with the last meeting you kept.\"",
}


def budget(meta):
    used, limit = int(meta.get("hintsUsed") or 0), int(meta.get("hintLimit") or 0)
    left = max(0, limit - used)
    return {"used": used, "limit": limit, "left": left,
            "nextLevel": HINT_LEVELS[min(used, len(HINT_LEVELS) - 1)] if left else None}


def exceeds(level, granted):
    """Does a reply at `level` give more than the granted hint level (None: no hint)? Unknown levels do."""
    if level not in HELP_LEVELS:
        return True
    return HELP_LEVELS.index(level) > HELP_LEVELS.index(granted or "none")


# Sent instead of a reply that failed the output check twice. Safe at every level, and never charged as a hint.
CANNED = (
    "Let's work through it with a small example. Take the first sample input and tell me, step by step, what you "
    "would do by hand.",
    "Talk me through your current plan. What does it do first, and what does it need to remember as it goes?",
    "Let me put it back to you: which part of the problem feels least clear right now, and what have you tried for it?",
    "Pick a very small input and trace your idea on it out loud. Where does it stop matching the expected output?",
)
INPUT_BLOCKED = ("I can't share a solution or change how the interview works, but I'm happy to help you think it "
                 "through. Where are you stuck? You can also ask me for a hint.")
TROUBLE = "Sorry, I lost my train of thought. Could you send that again?"


def canned(turn_number):
    return CANNED[turn_number % len(CANNED)]


def greeting(question):
    title = question.get("title")
    problem = f"We'll be working on a problem called \"{title}\". " if title else "We'll be working on one problem. "
    return (f"Hi, welcome! I'm your interviewer today, and it's good to have you here. {problem}Take a minute to read "
            "it, and when you're ready, tell me in your own words what it's asking. Think out loud as you go, and ask "
            "me about anything that's unclear before you start coding.")

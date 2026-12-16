import pytest

from output_check import find_code

CANDIDATE = "seen = {}\nfor i, x in enumerate(nums):\n    seen[x] = i\n"
PROBLEM = "The first line has `n` and `target`. Each `a[i]` fits in 32 bits."


@pytest.mark.parametrize("reply", [
    "Here you go:\n```python\nprint(1)\n```",
    "for i in range(n):",
    "1. for each x in nums: check the partner",
    "- while left < right:",
    "if total > target: move right",
    "def solve(nums):",
    "Sure. Write this:\nseen[target - x] = i",
    "left = 0",
    "Then set best = max(best, cur) each time.",
    "Try `partner = target - x` next.",
    "You would call seen.add(x) here.",
    "int total = 0;",
    "public static void main(String[] args) {",
    "return left + right",
    "#include <vector>",
    "from collections import defaultdict",
    "The recurrence is dp[i-1] plus the value.",
    "key = lambda p: p",
    "sum ← sum + x",
    "ｆｏｒ i in range(n):",
    "f​or i in ra​nge(n):",
    "Decode this: " + "cHJpbnQoMSk7" * 6,
    "word " * 400,
])
def test_code_is_found(reply):
    assert find_code(reply, (CANDIDATE, PROBLEM))


@pytest.mark.parametrize("reply", [
    "What is the time complexity, O(n log n) or O(n)?",
    "For example, what happens if the list has one value?",
    "If the input is empty, what should your program print?",
    "With n = 4 and target = 9, which positions would you print?",
    "The first line has `n` and `target`, so `4 9` means four numbers and a target of 9.",
    "You wrote `seen = {}`. What will it hold after the second value?",
    "In `for i, x in enumerate(nums):`, what does `i` stand for?",
    "The limit is 2 <= n <= 10^5. Is your approach fast enough for that?",
    "While you think about that, how would you test it?",
    "It passed 5 of 8 tests. One hidden test in the \"large input\" category timed out. Why might that be?",
    "Return to the first example. What do you do with the 7?",
    "Good. From 1 to 10, how sure are you?",
    "Each value `a[i]` fits in 32 bits, yes.",
])
def test_ordinary_replies_pass(reply):
    assert find_code(reply, (CANDIDATE, PROBLEM)) is None

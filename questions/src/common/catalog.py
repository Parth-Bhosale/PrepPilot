"""Topics, difficulties, languages and starter code. See contracts/api.md, "Topics"."""
import re

TOPICS = ("Arrays and hashing", "Strings", "Two pointers", "Trees", "Graphs", "Dynamic programming")
DIFFICULTIES = ("easy", "medium", "hard")
LANGUAGES = ("python", "java", "cpp")
DURATIONS = (20, 30, 45, 60)

SEED_PER_PAIR = 5  # questions per topic and difficulty after seeding
LOW_WATER = 2  # start a refill when a user has fewer unseen questions than this
HINT_LIMIT = 3

DIFFICULTY_GUIDE = {
    "easy": "One idea applied directly. Input up to about 10^4. A clear O(n) or O(n log n) solution.",
    "medium": "Needs the right data structure or a standard technique. Input up to about 10^5.",
    "hard": "Combines several techniques or needs a non-obvious insight. Input up to about 10^5.",
}

STARTER_CODE = {
    "python": (
        "import sys\n\n\n"
        "def main():\n"
        "    data = sys.stdin.read().split()\n"
        "    # Read the input described above, then print the answer.\n\n\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    ),
    "java": (
        "import java.io.*;\n"
        "import java.util.*;\n\n"
        "public class Main {\n"
        "    public static void main(String[] args) throws IOException {\n"
        "        BufferedReader in = new BufferedReader(new InputStreamReader(System.in));\n"
        "        // Read the input described above, then print the answer.\n"
        "    }\n"
        "}\n"
    ),
    "cpp": (
        "#include <bits/stdc++.h>\n"
        "using namespace std;\n\n"
        "int main() {\n"
        "    ios::sync_with_stdio(false);\n"
        "    cin.tie(nullptr);\n"
        "    // Read the input described above, then print the answer.\n"
        "    return 0;\n"
        "}\n"
    ),
}


def slug(topic):
    return re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")


TOPIC_BY_SLUG = {slug(t): t for t in TOPICS}


def pairs():
    return [(t, d) for t in TOPICS for d in DIFFICULTIES]

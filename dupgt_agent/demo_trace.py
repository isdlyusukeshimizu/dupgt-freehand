"""Only log successful test operations on the known, fictional demo IDs."""
import os
import re
from pathlib import Path

# A short diagnostic for this demo, not a security audit. Never log raw shell commands.
MOVIE = r"m0[1-4]"
IDS = rf"(?:-|{MOVIE}(?:,{MOVIE}){{0,3}})"
LINE = re.compile(rf"search_catalog matched={IDS} exact_title=(?:yes|no)|"
                  rf"recommend_movies reader=reader-0[12] top_k=[1-9][0-9]? exclude={IDS} ranked={IDS}")


def trace(line):
    file = os.environ.get("DUPGT_DEMO_TRACE")
    if not file or not LINE.fullmatch(line):
        return
    try:
        with Path(file).open("a", encoding="ascii") as out:
            out.write(line + "\n")
    except OSError:
        pass

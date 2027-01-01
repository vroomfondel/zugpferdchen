"""Remove the scenarios without XRechnung from KoSIT scenario files, in place.

Usage: python prune.py file...
"""

import re
import sys

SCENARIO = re.compile(r"<scenario>(?:(?!</scenario>).)*?</scenario>\s*", re.S)


def main(paths: list[str]) -> None:
    """Rewrite each file, keeping only scenarios that mention "xrechnung_".

    Args:
        paths: Scenario files to rewrite.
    """
    for path in paths:
        with open(path, encoding="utf-8") as stream:
            text = stream.read()
        # plain EN 16931 scenarios would match twice next to the current configuration
        text = SCENARIO.sub(lambda m: m[0] if "xrechnung_" in m[0] else "", text)
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(text)
        print(path, text.count("<scenario>"), "scenarios kept")


if __name__ == "__main__":
    main(sys.argv[1:])

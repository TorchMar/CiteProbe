"""Extract short model names without promoting every technical term to an alias."""

import re


def method_names(anchors: list[str]) -> set[str]:
    names = set()
    for anchor in anchors:
        # Only a standalone name, a parenthesized abbreviation, or a model label.
        match = re.fullmatch(
            r"([\w-]{3,})(?: (?:framework|model|method|algorithm|approach))?", anchor.strip(), re.IGNORECASE
        )
        tokens = re.findall(r"\(([\w-]{3,})\)", anchor)
        if match:
            tokens.append(match[1])
        names.update(token for token in tokens if sum(c.isupper() for c in token) >= 2)
    return names

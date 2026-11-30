"""Check the two public README outlines, local links, and paired download block."""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

OUTLINES = {
    "README.md": ("Benefits", "Features", "Downloads", "Installation", "Documentation", "License"),
    "README.de.md": (
        "Nutzen",
        "Funktionen",
        "Downloads",
        "Installation",
        "Dokumentation",
        "Lizenz",
    ),
}
START = "<!-- AUTO-DOWNLOADS:START -->"
END = "<!-- AUTO-DOWNLOADS:END -->"
LINK = re.compile(r'\]\(([^\s)]+)|\b(?:href|src|srcset)="([^"]+)"')


def main():
    root = Path(__file__).resolve().parents[1]
    blocks, errors = [], []
    for name, outline in OUTLINES.items():
        page = root / name
        source = page.read_text(encoding="utf-8")
        headings = tuple(re.findall(r"^## (.+)$", source, re.MULTILINE))
        if headings != outline:
            errors.append(f"{name}: expected the paired README outline")
        other = next(candidate for candidate in OUTLINES if candidate != name)
        if not any(other in pair for pair in LINK.findall(source.split(START, 1)[0])):
            errors.append(f"{name}: missing the language switch")
        if (
            source.count(START) != 1
            or source.count(END) != 1
            or source.index(END) < source.index(START)
        ):
            errors.append(f"{name}: invalid download markers")
        else:
            blocks.append(source.split(START, 1)[1].split(END, 1)[0])
        for markdown, html in LINK.findall(source):
            link = urlsplit(markdown or html)
            if not (link.scheme or link.netloc) and link.path:
                target = (page.parent / unquote(link.path)).resolve()
                if (target != root and root not in target.parents) or not target.exists():
                    errors.append(f"{name}: invalid local link {link.path}")
    if len(blocks) == 2 and blocks[0] != blocks[1]:
        errors.append("The two language versions have different download blocks")
    if errors:
        raise SystemExit("\n".join(errors))
    print("Paired README outlines, local links and download block verified.")


if __name__ == "__main__":
    main()

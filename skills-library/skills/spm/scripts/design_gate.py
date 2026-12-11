#!/usr/bin/env python3
"""Design gate: a client-facing visual is not shown to anyone until its brief proves it was built
from the house system, rendered at desktop and phone size, and passed a blind critic.

WHY (12/11/2026). The first CCW client console was drawn in a generic light canvas look (cream,
blue, Inter, grey photo boxes) although the Unite-Group portal already has its own tokens, shell
and photography; the restyle then went fully dark, against the founder's Open Horizon spec ("bright,
calm, high contrast, not dark"). Neither draft was rendered or critiqued before it reached Phill.
Every rule below is one of those failures turned into a check.

The brief is a markdown file (references/design-gate.md has the template) with these sections:

    ## Tokens   one or more  path:line  citations of the target product's colour/type tokens
    ## Shell    one or more  path:line  citations of the page frame/shell component it sits in
    ## Images   one or more owned image paths (no placeholders); each must exist
    ## Ground   `ground: #rrggbb` the page background; must be bright unless
                `dark-approved: <who> <DD/MM/YYYY>` records the founder's decision for this screen
    ## Renders  `desktop: <png>` and `phone: <png>`; both files must exist
    ## Critic   `verdict: PASS` and `score: N` (N >= 85) from the blind design-critic

    design_gate.py BRIEF [--root DIR]   exit 0 = may be shown, 1 = refused (reasons on stderr),
                                         2 = brief unreadable
Relative paths resolve against --root (default: the brief's folder). Stdlib only.
"""
import re
import sys
from pathlib import Path

# A citation is only ever a backtick-quoted `path:line`. Free prose ("5.4:1 contrast", "- tokens.css:1"
# without backticks) is never read as a citation: an allow-list shape, not a guess at what prose means.
CITE = re.compile(r"`([^`\s][^`]*\.[A-Za-z0-9]+):(\d+)`")
HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")
DATE = re.compile(r"\b\d{2}/\d{2}/\d{4}\b")
ASCII_INT = re.compile(r"^[0-9]+$")
MIN_GROUND_LUMINANCE = 0.6  # WCAG relative luminance; #F6F5F1 is about 0.91, #0d1020 about 0.006
MIN_CRITIC_SCORE = 85
PLACEHOLDER_WORDS = ("placeholder", "lorem", "todo", "tbd", "stock")


def sections(text):
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"^##\s+(\w+)", line)
        if m:
            cur = m.group(1).lower()
            out[cur] = []
        elif cur:
            out[cur].append(line)
    return {k: "\n".join(v) for k, v in out.items()}


def resolve(p, root):
    p = Path(p.strip().strip("`")).expanduser()
    return p if p.is_absolute() else root / p


def luminance(hexstr):
    m = HEX.match(hexstr.strip())
    if not m:
        return None
    def ch(v):
        c = int(v, 16) / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    h = m.group(1)
    r, g, b = ch(h[0:2]), ch(h[2:4]), ch(h[4:6])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def field(body, name):
    m = re.search(r"^\s*[-*]?\s*" + name + r"\s*:\s*(.+?)\s*$", body, flags=re.M | re.I)
    return m.group(1).strip().strip("`") if m else None


def check(brief_path, root=None):
    brief_path = Path(brief_path)
    root = Path(root) if root else brief_path.parent
    s = sections(brief_path.read_text(encoding="utf-8"))
    errs = []

    for name in ("tokens", "shell"):
        cites = CITE.findall(s.get(name, ""))
        if not cites:
            errs.append(f"{name}: no path:line citation of the target product's real {name} "
                        "(write it in backticks: `path:line`)")
        for path, line in cites:
            f = resolve(path, root)
            if not f.is_file():
                errs.append(f"{name}: cited file does not exist: {path}")
            elif int(line) < 1 or int(line) > len(f.read_text(encoding="utf-8", errors="replace").splitlines()):
                errs.append(f"{name}: line {line} is outside {path}")

    imgs = [ln.strip(" -*`") for ln in s.get("images", "").splitlines() if ln.strip(" -*`")]
    if not imgs:
        errs.append("images: no owned images listed; placeholders are not allowed")
    for img in imgs:
        if any(w in img.lower() for w in PLACEHOLDER_WORDS):
            errs.append(f"images: placeholder or stock entry: {img}")
        elif not resolve(img, root).is_file():
            errs.append(f"images: file does not exist: {img}")

    ground = field(s.get("ground", ""), "ground")
    lum = luminance(ground) if ground else None
    if lum is None:
        errs.append("ground: no `ground: #rrggbb` page background stated")
    elif lum < MIN_GROUND_LUMINANCE and not DATE.search(field(s.get("ground", ""), "dark-approved") or ""):
        errs.append(f"ground: {ground} is dark (luminance {lum:.3f} < {MIN_GROUND_LUMINANCE}); client screens "
                    "are bright (Open Horizon) unless `dark-approved: <who> <DD/MM/YYYY>` is recorded")

    for size in ("desktop", "phone"):
        shot = field(s.get("renders", ""), size)
        if not shot:
            errs.append(f"renders: no {size} render; nothing is shown unseen")
        elif not resolve(shot, root).is_file():
            errs.append(f"renders: {size} render file does not exist: {shot}")

    verdict = (field(s.get("critic", ""), "verdict") or "").upper()
    score = field(s.get("critic", ""), "score")
    if verdict != "PASS":
        errs.append("critic: no blind design-critic PASS recorded")
    if not (score and ASCII_INT.match(score) and int(score) >= MIN_CRITIC_SCORE):
        errs.append(f"critic: score missing or below {MIN_CRITIC_SCORE}")
    return errs


def main(argv):
    if not argv or argv[0].startswith("-"):
        print(__doc__)
        return 2
    root = argv[argv.index("--root") + 1] if "--root" in argv else None
    try:
        errs = check(argv[0], root)
    except OSError as e:
        sys.stderr.write(f"design gate: brief unreadable: {e}\n")
        return 2
    for e in errs:
        sys.stderr.write(f"REFUSED {e}\n")
    if errs:
        sys.stderr.write("design gate: REFUSED - do not show this visual; fix the brief's gaps first\n")
        return 1
    print("design gate: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

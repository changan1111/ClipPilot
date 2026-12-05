#!/usr/bin/env python3
"""Change the product name in ONE place.

1. Edit "name" in brand.json (one word, letters and digits, for example Acme).
2. Run:   python3 APPLY_BRAND.py            (add --dry-run first to see what would change)
3. Replace newsedit_core/ui/logo.png with the new logo (the script copies it into the offline settings folder).
4. Rename this project folder yourself (a script cannot rename the folder it runs in).

What it changes, in all three spellings:  ClipPilot -> Acme,  CLIPPILOT -> ACME,  clippilot -> acme
  - every text file: screens, launchers (.command, .bat), messages, tests, documents
  - file and folder names that contain the name (STOP_CLIPPILOT.bat, ClipPilot_Settings_HTML, the install PDFs' names)
  - the learning folder:  <learning folder>/feedback/<name in lower case>
It leaves alone: the version history notes (V*_NOTES.md), recovery_*, .git, your settings/config files (newsedit*.json, users.txt, LOGIN.txt)
and binary files. PDF file NAMES are changed; their CONTENT is not, so remake those two PDFs.
"""
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BRAND = ROOT / "brand.json"
SKIP_DIRS = {".git", "__pycache__", "recovery_V5_4", "cache", "node_modules", ".venv", "venv", "certs", "data", "models"}
SKIP_NAME = re.compile(r"^(V\d.*_NOTES\.md|V\d.*_COMPARISON\.md|newsedit.*\.json|users\.txt|LOGIN\.txt)$")
TEXT_EXT = {".py", ".js", ".html", ".css", ".md", ".txt", ".json", ".command", ".bat", ".sh", ".cfg", ".toml", ".yml", ".yaml", ".example"}
OK_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9]{1,30}$")



def build_regex(old):
    return re.compile("|".join(re.escape(x) for x in sorted({old, old.upper(), old.lower()}, key=len, reverse=True)))


def convert(old, new):
    table = {old: new, old.upper(): new.upper(), old.lower(): new.lower()}
    rx = build_regex(old)
    return rx, (lambda m: table[m.group(0)])


def files(root):
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts) or SKIP_NAME.match(p.name) and p.is_file():
            continue
        yield p


def main(argv, root=ROOT):
    dry = "--dry-run" in argv
    brand = json.loads((root / "brand.json").read_text(encoding="utf-8"))
    new, old = str(brand.get("name", "")).strip(), str(brand.get("applied", "")).strip()
    if not OK_NAME.match(new):
        print('brand.json "name" must be one word of letters and digits (for example Acme). Got: %r' % new)
        return 2
    if new == old:
        print("Nothing to do: brand.json name is already %s. Edit \"name\" first." % new)
        return 0
    rx, fn = convert(old, new)
    changed, renamed = [], []
    for p in files(root):
        if p.is_file() and p.suffix.lower() in TEXT_EXT and p.name != "APPLY_BRAND.py" and p.name != "brand.json":
            raw = p.read_bytes()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            out = rx.sub(fn, text)
            if out != text:
                changed.append(p.relative_to(root))
                if not dry:
                    p.write_bytes(out.encode("utf-8"))      # bytes: line endings stay exactly as they were
    # names, deepest first so a folder is renamed after what is inside it
    for p in sorted([x for x in files(root)], key=lambda x: len(x.parts), reverse=True):
        if rx.search(p.name):
            target = p.with_name(rx.sub(fn, p.name))
            renamed.append((p.relative_to(root), target.name))
            if not dry:
                p.rename(target)
    logo = root / "newsedit_core" / "ui" / "logo.png"
    offline = root / (new + "_Settings_HTML")
    if not dry and offline.is_dir():
        for name in ("settings.html", "settings.css", "settings.js", "logo.png"):
            src = (root / "newsedit_core" / "ui" / name)
            if src.exists():
                shutil.copyfile(src, offline / name)
    if not dry:
        brand["applied"] = new
        (root / "brand.json").write_text(json.dumps(brand, indent=2) + "\n", encoding="utf-8")
    print(("DRY RUN - nothing written.\n" if dry else "") + "%s -> %s: %d text file(s) changed, %d name(s) renamed." % (old, new, len(changed), len(renamed)))
    for r in renamed:
        print("  rename  %s -> %s" % r)
    print("\nStill to do by hand:\n  1. replace newsedit_core/ui/logo.png with the %s logo%s\n  2. remake the two INSTALL_*.pdf (their names changed, their text did not)\n  3. rename this project folder to %s\n  4. existing settings files (newsedit*.json) keep their old folder paths; change them if the folders moved\n  5. learning folder is now <learning folder>/feedback/%s  (move existing cuts and finals there)"
          % (new, " (and copy it to " + offline.name + ")" if offline.is_dir() else "", new, new.lower()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

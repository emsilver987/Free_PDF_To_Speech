#!/usr/bin/env python3
"""Print a deb822 sources file that adds Ubuntu's "universe" component.

Reads the existing Ubuntu entries (default /etc/apt/sources.list.d/ubuntu.sources)
and, for every enabled stanza that lacks "universe", emits a stanza with the same
Types/URIs/Suites/Signed-By and only "Components: universe". Prints nothing if
universe is already enabled everywhere.

Used by SETUP.sh because add-apt-repository (software-properties 0.99.x) only
edits /etc/apt/sources.list and can't enable components in deb822 files.
"""

import sys

KEEP_FIELDS = ("Types", "URIs", "Suites", "Signed-By")


def parse_stanzas(text):
    stanzas, current, last_key = [], {}, None
    for line in text.splitlines():
        if not line.strip():
            if current:
                stanzas.append(current)
            current, last_key = {}, None
        elif line.startswith("#"):
            continue
        elif line[0] in " \t" and last_key:  # continuation line (e.g. inline key)
            current[last_key] += "\n" + line
        elif ":" in line:
            key, value = line.split(":", 1)
            last_key = key.strip()
            current[last_key] = value.strip()
    if current:
        stanzas.append(current)
    return stanzas


def universe_stanzas(text):
    out = []
    for stanza in parse_stanzas(text):
        if stanza.get("Enabled", "yes").lower() == "no":
            continue
        if "URIs" not in stanza or "Suites" not in stanza:
            continue
        if "universe" in stanza.get("Components", "").split():
            continue
        lines = [f"{k}: {stanza[k]}" for k in KEEP_FIELDS if k in stanza]
        lines.append("Components: universe")
        out.append("\n".join(lines))
    return out


def main(argv):
    path = argv[1] if len(argv) > 1 else "/etc/apt/sources.list.d/ubuntu.sources"
    with open(path) as f:
        stanzas = universe_stanzas(f.read())
    if stanzas:
        print("# Added by Document to Speech SETUP.sh: enables Ubuntu's 'universe'")
        print("# component (needed for ffmpeg and tesseract). Delete this file to undo.")
        print()
        print("\n\n".join(stanzas))


if __name__ == "__main__":
    main(sys.argv)

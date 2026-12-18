"""Tests for scripts/universe_sources.py (used by SETUP.sh on Ubuntu 24.04+)"""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "universe_sources", Path(__file__).resolve().parent.parent / "scripts" / "universe_sources.py")
universe_sources = importlib.util.module_from_spec(spec)
spec.loader.exec_module(universe_sources)

# The user's real ubuntu.sources: universe missing from both stanzas
NO_UNIVERSE = """Types: deb
URIs: http://us.archive.ubuntu.com/ubuntu/
Suites: noble noble-updates noble-backports
Components: main restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
URIs: https://security.ubuntu.com/ubuntu/
Suites: noble-security
Components: main restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
"""


def test_adds_universe_for_every_stanza_missing_it():
    stanzas = universe_sources.universe_stanzas(NO_UNIVERSE)
    assert stanzas == [
        "Types: deb\nURIs: http://us.archive.ubuntu.com/ubuntu/\n"
        "Suites: noble noble-updates noble-backports\n"
        "Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\nComponents: universe",
        "Types: deb\nURIs: https://security.ubuntu.com/ubuntu/\nSuites: noble-security\n"
        "Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\nComponents: universe",
    ]


def test_nothing_to_add_when_universe_already_enabled():
    enabled = NO_UNIVERSE.replace("main restricted multiverse", "main restricted universe multiverse")
    assert universe_sources.universe_stanzas(enabled) == []


def test_skips_disabled_incomplete_and_comment_lines():
    text = """# a comment
Types: deb
URIs: http://old.example/ubuntu/
Suites: noble
Components: main
Enabled: no

Types: deb
Components: main

Types: deb
URIs: http://archive.ubuntu.com/ubuntu/
# inline comment
Suites: noble
Components: main
Signed-By:
 -----BEGIN PGP PUBLIC KEY BLOCK-----
 abc
"""
    stanzas = universe_sources.universe_stanzas(text)
    assert len(stanzas) == 1
    assert "URIs: http://archive.ubuntu.com/ubuntu/" in stanzas[0]
    assert "-----BEGIN PGP PUBLIC KEY BLOCK-----" in stanzas[0]  # inline key kept intact
    assert stanzas[0].endswith("Components: universe")


def test_main_prints_file_or_nothing(tmp_path, capsys):
    src = tmp_path / "ubuntu.sources"
    src.write_text(NO_UNIVERSE)
    universe_sources.main(["prog", str(src)])
    out = capsys.readouterr().out
    assert out.startswith("# Added by Document to Speech SETUP.sh")
    assert out.count("Components: universe") == 2

    src.write_text(NO_UNIVERSE.replace("restricted multiverse", "restricted universe multiverse"))
    universe_sources.main(["prog", str(src)])
    assert capsys.readouterr().out == ""

"""Fundorte der echten Logic-Dateien für Format-Tests (nur lesen, nie ändern)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

FIXTURE_PROJECT = Path(os.environ.get(
    "LOGICGEN_FIXTURE_PROJECT",
    "/private/tmp/claude-501/s/641097866058/scratchpad/logic-fixtures/Orchester-Dateitest 2512.logicx"))
CURRENT_PD = FIXTURE_PROJECT / "Alternatives" / "000" / "ProjectData"
BACKUP_PD = FIXTURE_PROJECT / "Alternatives" / "000" / "Project File Backups" / "00" / "ProjectData"

HORN_CST = Path("/Library/Application Support/Logic/Channel Strip Settings/Instrument/"
                "10 Orchestral/02 Brass/French Horn Section Legato.cst")
CLAR_CST = Path("/Library/Application Support/Logic/Channel Strip Settings/Instrument/"
                "10 Orchestral/01 Woodwinds/Clarinet Legato.cst")
TOY_CELESTA_PATCH = Path.home() / "Music/Logic Pro Library.bundle/Patches/Instrument/Mallet/Toy Celesta.patch"
COMPRESSOR_DEFAULT_PST = Path("/Library/Application Support/Logic/Plug-In Settings/Compressor/#default.pst")


def need(*paths: Path) -> None:
    for p in paths:
        if not p.exists():
            pytest.skip(f"Logic-Testdatei fehlt: {p}")

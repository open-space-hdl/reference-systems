# ---------------------------------------------------------------------------------------------------
# Copyright (c) 2026 by Julian Schneider
# Authors: Julian Schneider
# ---------------------------------------------------------------------------------------------------
"""The requirement IDs of the cores at their pinned versions, for the requirements that the test cases of a hardware
test confirm (REQUIREMENTS of systems/<system>/sw/hardware_test.py).

A token of REQUIREMENTS is <core>:<group>-<ids>, as a procedure writes it: OFB:DL-LR-01..05, OFB:MG-ST-01/02/04..07,
or a whole group, OFB:MG-IF. An ID is documented when the compliance matrix of its core (docs/compliance.md, the
requirements that trace to a clause of the standard) or a module specification of the core
(hdl/<module>/docs/specification.md, every requirement, those without a clause included) names it, in the checkout of
the core in cores/.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORES = {"OFB": "openfibre", "ORMAP": "openrmap", "SPP": "openspp", "OCP": "opencompact", "OCR": "opencrypto"}
NAMES = {"OFB": "OpenFibre", "ORMAP": "OpenRMAP", "SPP": "OpenSPP", "OCP": "OpenCompact", "OCR": "OpenCrypto"}
ID = re.compile(r"(?<![\w-])[A-Z]{2,4}(?:-[A-Z]{2,4})?-\d\d(?![\w])")
TOKEN = re.compile(r"^([A-Z]{2,4}(?:-[A-Z]{2,4})?)(?:-(\d\d(?:(?:\.\.|/)\d\d)*))?$")


def expand(token: str) -> tuple[str, list[str]]:
    """The core and the IDs of a token: OFB:MG-ST-01/02/04..06 gives ("OFB", ["MG-ST-01", "MG-ST-02", "MG-ST-04",
    "MG-ST-05", "MG-ST-06"]); a whole group, OFB:MG-IF, gives ("OFB", ["MG-IF"])."""
    core, rest = token.split(":", 1)
    m = TOKEN.match(rest)
    if core not in CORES or not m:
        raise ValueError(f"requirement token {token!r}")
    group, numbers = m[1], m[2]
    if numbers is None:
        return core, [group]
    ids = []
    for part in numbers.split("/"):
        first, _, last = part.partition("..")
        ids += [f"{group}-{n:02d}" for n in range(int(first), int(last or first) + 1)]
    return core, ids


def documented(core: str, root: Path = ROOT) -> set[str]:
    """Every requirement ID that the documents of the core in cores/ name (module documentation)."""
    base = root / "cores" / CORES[core]
    texts = [base / "docs" / "compliance.md"] + sorted(base.glob("hdl/*/docs/specification.md"))
    return {i for path in texts for i in ID.findall(path.read_text(encoding="utf-8"))}


def undocumented(requirements: dict, root: Path = ROOT) -> list[str]:
    """The IDs of the tokens of a REQUIREMENTS table that no document of their core names, and the groups of which no
    document names an ID, as <core>:<ID>."""
    known: dict[str, set[str]] = {}
    out = []
    for tokens in requirements.values():
        for token in tokens:
            core, ids = expand(token)
            ids_of_core = known.setdefault(core, documented(core, root))
            for i in ids:
                found = i in ids_of_core if i[-1].isdigit() else any(d.startswith(i + "-") for d in ids_of_core)
                if not found:
                    out.append(f"{core}:{i}")
    return sorted(set(out))


def section_table(procedure: Path, heading: str = "### Requirements per test case") -> dict[tuple[str, str], list[str]]:
    """The table of a procedure below heading, with the columns test case, core and requirements: {(test case, core
    prefix): [token without the prefix of the core, ...]}."""
    text = procedure.read_text(encoding="utf-8").split(heading, 1)[1].split("\n#", 1)[0]
    prefixes = {name: prefix for prefix, name in NAMES.items()}
    out = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 3 or not cells[0].startswith("TC-RS-HW-"):
            continue
        out[(cells[0], prefixes[cells[1]])] = [t.strip() for t in cells[2].split(",")]
    return out


def as_table(requirements: dict) -> dict[tuple[str, str], list[str]]:
    """A REQUIREMENTS table in the form of section_table."""
    out: dict[tuple[str, str], list[str]] = {}
    for test, tokens in requirements.items():
        for token in tokens:
            core, rest = token.split(":", 1)
            out.setdefault((test, core), []).append(rest)
    return out

# ---------------------------------------------------------------------------------------------------
# Copyright (c) 2026 by Julian Schneider
# Authors: Julian Schneider
# ---------------------------------------------------------------------------------------------------
"""The requirement IDs that the hardware tests of the systems name (REQUIREMENTS of sw/hardware_test.py) are those of
the documents of the cores at their pinned versions (refsys.coreids)."""

from pathlib import Path

import pytest

from refsys import coreids, systest

ROOT = Path(__file__).resolve().parents[2]
SYSTEMS = ("spfi_compress", "spfi_encrypt", "spfi_compress_encrypt")


@pytest.mark.parametrize("system", SYSTEMS)
def test_every_requirement_id_is_in_the_documents_of_its_core(system):
    (ht,) = systest.system_modules(ROOT / "systems" / system / "sw", "hardware_test")
    assert ht.REQUIREMENTS and coreids.undocumented(ht.REQUIREMENTS) == []


def test_the_tokens_of_a_requirement_table():
    assert coreids.expand("OFB:MG-ST-01/02/04..06") == ("OFB", ["MG-ST-01", "MG-ST-02", "MG-ST-04", "MG-ST-05",
                                                                "MG-ST-06"])
    assert coreids.expand("OFB:LN-INIT-01..03") == ("OFB", ["LN-INIT-01", "LN-INIT-02", "LN-INIT-03"])
    assert coreids.expand("OFB:MG-IF") == ("OFB", ["MG-IF"])
    with pytest.raises(ValueError):
        coreids.expand("XYZ:AB-01")


def test_an_id_that_no_document_of_its_core_names_is_found():
    # an ID beyond the last of its group, a group without requirements and an ID of another core
    assert coreids.undocumented({"TC-RS-HW-14": ("OCR:MG-INJ-01", "OCR:MG-INJ-99", "OCR:ZZ-QQ", "SPP:MG-INJ-01")}) == [
        "OCR:MG-INJ-99", "OCR:ZZ-QQ", "SPP:MG-INJ-01"]

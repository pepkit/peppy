import pandas as pd
import pytest

from peppy import Project
from peppy.utils import is_blank, unpopulated_env_var


@pytest.mark.parametrize(
    "value, blank",
    [("", True), (None, True), (float("nan"), True), (pd.NA, True), ("a", False)],
)
def test_is_blank(value, blank):
    assert is_blank(value) is blank


def test_blank_subsample_cells_are_skipped(tmp_path):
    (tmp_path / "s.csv").write_text("sample_name,p\nx,1\n")
    (tmp_path / "sub.csv").write_text("sample_name,file\nx,f1\nx,\nx,f3\n")
    (tmp_path / "c.yaml").write_text(
        "pep_version: 2.1.0\nsample_table: s.csv\nsubsample_table: sub.csv\n"
    )
    assert Project(str(tmp_path / "c.yaml")).samples[0]["file"] == ["f1", "f3"]


def test_env_var_warning_covers_every_form(caplog):
    with caplog.at_level("WARNING"):
        unpopulated_env_var({"$ALONE", "$SLASH/", "${BRACES}/a/b.txt", "$P/a", "$P"})
    for name in ("ALONE", "SLASH", "BRACES", "P"):
        assert f"${name}/" in caplog.text

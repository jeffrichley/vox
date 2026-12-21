from pathlib import Path

from vox import schemas


def test_checked_in_schemas_match_the_code() -> None:
    assert schemas.drift(Path(__file__).parent.parent / "schemas") == []


def test_drift_names_a_changed_missing_and_unexpected_file(tmp_path: Path) -> None:
    for name, text in schemas.generate().items():
        (tmp_path / name).write_text(text)
    (tmp_path / "status.json").write_text("{}")
    (tmp_path / "error.json").unlink()
    (tmp_path / "extra.json").write_text("{}")
    assert schemas.drift(tmp_path) == ["error.json", "extra.json", "status.json"]


def test_every_operation_has_a_schema() -> None:
    assert {"request.json", "error.json", "status.json"} <= schemas.generate().keys()

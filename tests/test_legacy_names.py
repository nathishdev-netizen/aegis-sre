"""Settings and data saved under the product's old name, Aegis, keep working."""

from app.config import apply_legacy_names


def test_old_setting_fills_in_the_new_name(tmp_path):
    env = {"AEGIS_OPERATOR_TOKEN": "old"}
    apply_legacy_names(env, home=tmp_path)
    assert env["ATANDRA_OPERATOR_TOKEN"] == "old"


def test_new_setting_wins_over_the_old_one(tmp_path):
    env = {"AEGIS_OPERATOR_TOKEN": "old", "ATANDRA_OPERATOR_TOKEN": "new"}
    apply_legacy_names(env, home=tmp_path)
    assert env["ATANDRA_OPERATOR_TOKEN"] == "new"


def test_old_data_folder_is_linked_not_moved(tmp_path):
    (tmp_path / ".aegis" / "projects").mkdir(parents=True)
    apply_legacy_names({}, home=tmp_path)
    assert (tmp_path / ".atandra").is_symlink()
    assert (tmp_path / ".atandra" / "projects").is_dir()
    assert (tmp_path / ".aegis" / "projects").is_dir()


def test_existing_new_data_folder_is_left_alone(tmp_path):
    (tmp_path / ".aegis").mkdir()
    (tmp_path / ".atandra").mkdir()
    apply_legacy_names({}, home=tmp_path)
    assert not (tmp_path / ".atandra").is_symlink()


def test_fresh_install_creates_nothing(tmp_path):
    env = {}
    apply_legacy_names(env, home=tmp_path)
    assert not (tmp_path / ".atandra").exists() and env == {}

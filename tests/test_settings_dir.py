from ac_translator import settings


def test_data_dir_is_in_app_folder_and_copies_old_data(tmp_path, monkeypatch):
    monkeypatch.delenv("ACTRANSLATOR_HOME")
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setattr(settings, "app_dir", lambda: tmp_path / "app")
    old = tmp_path / "roaming" / "ACTranslator"
    (old / "snapshots").mkdir(parents=True)
    (old / "settings.json").write_text("old", encoding="utf-8")

    settings.prepare_data_dir()
    new = tmp_path / "app" / "data"
    assert settings.data_dir() == new
    assert (new / "settings.json").read_text(encoding="utf-8") == "old"
    assert (new / "snapshots").is_dir()
    assert (old / "settings.json").is_file()

    # 2回目以降は上書きしない
    (new / "settings.json").write_text("new", encoding="utf-8")
    settings.prepare_data_dir()
    assert (new / "settings.json").read_text(encoding="utf-8") == "new"

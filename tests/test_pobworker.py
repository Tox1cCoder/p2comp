from io import StringIO

from poe2c import pobworker


def test_worker_preserves_caller_folder_on_startup_error(tmp_path, monkeypatch):
    def missing_runtime(path):
        raise OSError("missing runtime")

    monkeypatch.setattr(pobworker, "Lua", missing_runtime)
    folder = tmp_path / "existing"
    folder.mkdir()
    marker = folder / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    assert pobworker._serve(tmp_path, StringIO(), StringIO(), folder) == 2
    assert marker.read_text(encoding="utf-8") == "keep"

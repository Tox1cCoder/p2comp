import json
import shutil
from pathlib import Path

import pytest

from poe2c import cli, desktop, evaluator, pobapp, pobpatch

REPO = Path(__file__).resolve().parent.parent
PATCH = REPO / "tools" / "patches" / "pob-0.26.0-import-and-spirit.patch"
LOCAL_POB = REPO / "POB"


@pytest.fixture(autouse=True)
def no_pob_window(monkeypatch):
    monkeypatch.setattr(pobapp, "is_running", lambda: False)


def make_pob(base: Path, version: str = "0.26.0", fixes: tuple[str, ...] = ("quest_rewards", "skill_weapon_set",
             "stats_weapon_set", "resistance_penalty")) -> Path:
    """A PoB folder whose two patched files hold the markers of the given fixes."""
    base.mkdir(parents=True, exist_ok=True)
    write_manifest(base, version)
    files: dict[str, list[str]] = {"Classes/ImportTab.lua": ["-- PoB"], "Modules/Build.lua": ["-- PoB"]}
    for fix_id, _label, rel, marker in pobpatch._fixes(version):
        if fix_id in fixes:
            files[rel].append("\t" + marker)
    for rel, lines in files.items():
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return base


def write_manifest(base: Path, version: str) -> None:
    (base / "manifest.xml").write_text(
        f'<?xml version="1.0"?><PoBVersion><Version branch="master" number="{version}" platform="win32"/></PoBVersion>',
        encoding="utf-8")


def unpatched_pob(base: Path, newline: str = "\r\n", version: str = "0.26.0") -> Path:
    """A PoB folder whose files hold exactly what the real patch expects, at its line numbers, with
    PoB's CRLF line ends; the lines in between are filler."""
    base.mkdir(parents=True, exist_ok=True)
    write_manifest(base, version)
    patch = PATCH.with_name(f"pob-{version}-import-and-spirit.patch")
    for rel, hunks in pobpatch.parse_patch(patch.read_text(encoding="utf-8")):
        lines: list[str] = []
        for hunk in hunks:
            while len(lines) < hunk.old_start - 1:
                lines.append(f"-- filler {len(lines) + 1}")
            lines.extend(hunk.old)
        lines += ["-- end", ""]
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / rel).write_bytes(newline.join(lines).encode("utf-8"))
    return base


def file_bytes(pob: Path) -> dict[str, bytes]:
    return {rel: (pob / rel).read_bytes() for rel in ("Classes/ImportTab.lua", "Modules/Build.lua")}


# ---------------------------------------------------------------- status


@pytest.mark.parametrize("version", pobpatch.SUPPORTED_VERSIONS)
def test_every_marker_is_a_line_the_patch_adds(version):
    text = pobpatch.find_patch_file(version).read_text(encoding="utf-8")
    added = [line[1:] for line in text.splitlines()
             if line.startswith("+") and not line.startswith("+++")]
    for fix_id, _label, rel, marker in pobpatch._fixes(version):
        assert any(marker in line for line in added), fix_id
        assert f"b/POB/{rel}" in text, rel


def test_patched_pob_is_applied(tmp_path):
    out = pobpatch.status(make_pob(tmp_path / "pob"))
    assert out["state"] == "applied" and out["pob_version"] == "0.26.0" and out["version_matches"]
    assert all(f["applied"] for f in out["fixes"]) and "apply" not in out and "can_apply" not in out


def test_unsupported_pob_does_not_offer_a_patch(tmp_path):
    pob = make_pob(tmp_path / "pob", version="0.99.0", fixes=())
    before = file_bytes(pob)
    out = pobpatch.status(pob)
    assert out["state"] == "missing" and out["version_matches"] is False
    assert out["can_apply"] is False and out["patch"] is None
    with pytest.raises(pobpatch.PatchError, match=r"0\.99\.0 has no matching patch"):
        pobpatch.apply_patch(pob)
    assert file_bytes(pob) == before


def test_missing_patch_file_cannot_be_applied(tmp_path, monkeypatch):
    monkeypatch.setattr(pobpatch, "find_patch_file", lambda version: None)
    out = pobpatch.status(make_pob(tmp_path / "pob", fixes=()))
    assert out["can_apply"] is False and PATCH.name in out["apply"]
    with pytest.raises(LookupError):
        pobpatch.apply_patch(tmp_path / "pob")


def test_the_patch_is_found_in_the_source_checkout():
    assert pobpatch.find_patch_file("0.26.0") == PATCH


@pytest.mark.parametrize("version", pobpatch.SUPPORTED_VERSIONS)
def test_app_selects_matching_patch_and_reverts_it(tmp_path, version):
    pob = unpatched_pob(tmp_path / "pob", version=version)
    before = file_bytes(pob)
    out = pobpatch.status(pob)
    assert out["version_matches"] and out["can_apply"]
    assert out["patch"] == f"pob-{version}-import-and-spirit.patch"
    assert pobpatch.apply_patch(pob)["status"]["state"] == "applied"
    assert pobpatch.apply_patch(pob)["changed"] is False
    assert pobpatch.apply_patch(pob, reverse=True)["status"]["state"] == "missing"
    assert file_bytes(pob) == before


def test_some_fixes_is_partial(tmp_path):
    out = pobpatch.status(make_pob(tmp_path / "pob", fixes=("quest_rewards",)))
    assert out["state"] == "partial"
    assert [f["id"] for f in out["fixes"] if not f["applied"]] == ["skill_weapon_set", "stats_weapon_set", "resistance_penalty"]


def test_unreadable_file_is_reported_not_guessed(tmp_path):
    pob = make_pob(tmp_path / "pob")
    (pob / "Modules" / "Build.lua").unlink()
    out = pobpatch.status(pob)
    assert out["state"] == "partial"
    assert [f["applied"] for f in out["fixes"]] == [True, True, None, True]
    assert len(out["errors"]) == 1 and "Modules/Build.lua" in out["errors"][0]


def test_missing_manifest_gives_no_version(tmp_path):
    pob = make_pob(tmp_path / "pob")
    (pob / "manifest.xml").unlink()
    out = pobpatch.status(pob)
    assert out["pob_version"] is None and out["version_matches"] is False and out["state"] == "applied"


def test_no_pob_folder():
    assert pobpatch.status(None)["state"] == "no_pob"
    with pytest.raises(LookupError):
        pobpatch.apply_patch(None)


# ---------------------------------------------------------------- reading the patch


def test_the_real_patch_parses():
    files = pobpatch.parse_patch(PATCH.read_text(encoding="utf-8"))
    assert [rel for rel, _ in files] == ["Classes/ImportTab.lua", "Modules/Build.lua"]
    assert [len(h) for _, h in files] == [8, 1]
    build = files[1][1][0]
    assert build.old_start == 1194 and len(build.new) == len(build.old) + 1


@pytest.mark.parametrize("path", ["b/../Classes/x.lua", "b/POB/../../x.lua", "b/POB/C:/x.lua", "POB/x.lua", "b/POB/"])
def test_paths_outside_the_pob_folder_are_refused(path):
    with pytest.raises(pobpatch.PatchError):
        pobpatch.parse_patch(f"--- a/{path}\n+++ {path}\n@@ -1,1 +1,1 @@\n-a\n+b\n")


def test_a_truncated_hunk_is_refused():
    with pytest.raises(pobpatch.PatchError):
        pobpatch.parse_patch("--- a/POB/x.lua\n+++ b/POB/x.lua\n@@ -1,3 +1,3 @@\n a\n-b\n")


# ---------------------------------------------------------------- applying


def test_apply_keeps_crlf_and_revert_restores_every_byte(tmp_path):
    pob = unpatched_pob(tmp_path / "pob")
    before = file_bytes(pob)
    assert pobpatch.status(pob)["state"] == "missing"

    out = pobpatch.apply_patch(pob, PATCH)
    assert out["changed"] is True and out["status"]["state"] == "applied" and out["pob_running"] is False
    assert out["files"] == [{"file": "Classes/ImportTab.lua", "changed": 8, "already": 0},
                            {"file": "Modules/Build.lua", "changed": 1, "already": 0}]
    for rel, data in file_bytes(pob).items():
        assert data.count(b"\r\n") == data.count(b"\n"), rel  # no bare LF from the LF patch
        assert data != before[rel]
    assert not list(pob.rglob("*.poe2c-tmp"))

    again = pobpatch.apply_patch(pob, PATCH)
    assert again["changed"] is False and [f["already"] for f in again["files"]] == [8, 1]

    back = pobpatch.apply_patch(pob, PATCH, reverse=True)
    assert back["changed"] is True and back["status"]["state"] == "missing"
    assert file_bytes(pob) == before


def test_lf_files_stay_lf(tmp_path):
    pob = unpatched_pob(tmp_path / "pob", newline="\n")
    pobpatch.apply_patch(pob, PATCH)
    assert all(b"\r" not in data for data in file_bytes(pob).values())


def test_a_partial_patch_is_finished(tmp_path):
    pob = unpatched_pob(tmp_path / "pob")
    full = unpatched_pob(tmp_path / "full")
    pobpatch.apply_patch(full, PATCH)
    shutil.copyfile(full / "Modules" / "Build.lua", pob / "Modules" / "Build.lua")  # one file already patched
    assert pobpatch.status(pob)["state"] == "partial"
    out = pobpatch.apply_patch(pob, PATCH)
    assert out["files"][1] == {"file": "Modules/Build.lua", "changed": 0, "already": 1}
    assert out["status"]["state"] == "applied" and file_bytes(pob) == file_bytes(full)


def test_shifted_lines_still_apply(tmp_path):
    pob = unpatched_pob(tmp_path / "pob")
    path = pob / "Modules" / "Build.lua"
    path.write_bytes(b"-- added by a newer PoB\r\n" * 5 + path.read_bytes())
    assert pobpatch.apply_patch(pob, PATCH)["status"]["state"] == "applied"


def test_a_pob_that_does_not_match_changes_nothing(tmp_path):
    pob = unpatched_pob(tmp_path / "pob")
    build = pob / "Modules" / "Build.lua"
    build.write_bytes(build.read_bytes().replace(b"mainSocketGroup = tostring(self.mainSocketGroup),",
                                                 b"mainSocketGroup = self.mainSocketGroup,"))
    before = file_bytes(pob)
    with pytest.raises(pobpatch.PatchError, match="Modules/Build.lua"):
        pobpatch.apply_patch(pob, PATCH)
    assert file_bytes(pob) == before  # ImportTab.lua matched, but is not written either
    assert not list(pob.rglob("*.poe2c-tmp"))


def test_a_missing_file_changes_nothing(tmp_path):
    pob = unpatched_pob(tmp_path / "pob")
    (pob / "Modules" / "Build.lua").unlink()
    before = (pob / "Classes" / "ImportTab.lua").read_bytes()
    with pytest.raises(pobpatch.PatchError, match="cannot read Modules/Build.lua"):
        pobpatch.apply_patch(pob, PATCH)
    assert (pob / "Classes" / "ImportTab.lua").read_bytes() == before


def test_a_patch_without_a_fix_marker_writes_nothing(tmp_path):
    pob = make_pob(tmp_path / "pob", fixes=())
    patch = tmp_path / "other.patch"
    patch.write_text("--- a/POB/Modules/Build.lua\n+++ b/POB/Modules/Build.lua\n@@ -1,1 +1,2 @@\n -- PoB\n+-- other\n",
                     encoding="utf-8")
    before = file_bytes(pob)
    with pytest.raises(pobpatch.PatchError, match="nothing was changed"):
        pobpatch.apply_patch(pob, patch)
    assert file_bytes(pob) == before


def test_a_hunk_that_only_removes_its_last_lines(tmp_path):
    # Its new text is the start of its old text: both match at the same line, and the longer one wins.
    target = tmp_path / "Modules" / "Build.lua"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"a\r\nb\r\nc\r\n")
    patch = tmp_path / "cut.patch"
    patch.write_text("--- a/POB/Modules/Build.lua\n+++ b/POB/Modules/Build.lua\n@@ -1,3 +1,2 @@\n a\n b\n-c\n",
                     encoding="utf-8")
    files = pobpatch.parse_patch(patch.read_text(encoding="utf-8"))
    lines, _ = pobpatch._split(target.read_bytes())
    out, changed, present = pobpatch._patch_file("Modules/Build.lua", lines, files[0][1], reverse=False)
    assert out == ["a", "b", ""] and (changed, present) == (1, 0)
    out2, changed2, present2 = pobpatch._patch_file("Modules/Build.lua", out, files[0][1], reverse=False)
    assert out2 == out and (changed2, present2) == (0, 1)


def test_a_running_pob_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(pobapp, "is_running", lambda: True)
    assert pobpatch.apply_patch(unpatched_pob(tmp_path / "pob"), PATCH)["pob_running"] is True


@pytest.mark.skipif(not (LOCAL_POB / "Classes" / "ImportTab.lua").is_file(), reason="no local PoB in POB\\")
def test_the_patch_round_trips_on_the_local_pob(tmp_path):
    """The real PoB files (CRLF): a copy is patched, reported applied, and reverted byte for byte."""
    pob = tmp_path / "pob"
    for rel in ("Classes/ImportTab.lua", "Modules/Build.lua", "manifest.xml"):
        (pob / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(LOCAL_POB / rel, pob / rel)
    before = file_bytes(pob)
    if pobpatch.status(pob)["state"] != "missing":  # patched, or patched before a fix was added
        pobpatch.apply_patch(pob, reverse=True)
        assert pobpatch.status(pob)["state"] == "missing"
        before = file_bytes(pob)
    assert pobpatch.apply_patch(pob)["status"]["state"] == "applied"
    pobpatch.apply_patch(pob, reverse=True)
    assert file_bytes(pob) == before


# ---------------------------------------------------------------- window and command line


def test_settings_button_applies_and_restarts_idle_workers(conn, tmp_path, monkeypatch):
    pob = unpatched_pob(tmp_path / "pob")
    monkeypatch.setattr(evaluator, "find_pob_dir", lambda conn: pob)
    closed = []
    monkeypatch.setattr(evaluator.POOL, "close_all", lambda: closed.append(True))
    api = desktop.Api()
    assert api.settings()["pob_patch"]["can_apply"] is True
    out = api.apply_pob_patch()
    assert out["changed"] is True and out["status"]["state"] == "applied" and closed == [True]
    assert api.settings()["pob_patch"]["state"] == "applied"
    assert api.apply_pob_patch()["changed"] is False and closed == [True]


def test_settings_button_reports_a_mismatch_as_an_error(conn, tmp_path, monkeypatch):
    pob = make_pob(tmp_path / "pob", version="0.27.0", fixes=())
    monkeypatch.setattr(evaluator, "find_pob_dir", lambda conn: pob)
    out = desktop.Api().apply_pob_patch()
    assert out["kind"] == "PatchError" and "nothing was changed" in out["error"]


def test_command_line(conn, tmp_path, capsys):
    pob = unpatched_pob(tmp_path / "pob")
    assert cli.main(["pob-patch", "--pob-dir", str(pob)]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "missing"
    assert cli.main(["pob-patch", "--pob-dir", str(pob), "--apply"]) == 0
    assert json.loads(capsys.readouterr().out)["status"]["state"] == "applied"
    assert cli.main(["pob-patch", "--pob-dir", str(pob), "--revert"]) == 0
    assert json.loads(capsys.readouterr().out)["status"]["state"] == "missing"
    write_manifest(pob, "0.27.0")
    (pob / "Modules" / "Build.lua").write_text("-- other\n", encoding="utf-8")
    assert cli.main(["pob-patch", "--pob-dir", str(pob), "--apply"]) == 1
    assert "does not match" in capsys.readouterr().err


def test_a_write_failure_changes_nothing_and_leaves_no_temp_file(tmp_path, monkeypatch):
    pob = unpatched_pob(tmp_path / "pob")
    before = file_bytes(pob)
    create_temp = pobpatch.NamedTemporaryFile

    def fail_for_build(**kwargs):
        if kwargs["prefix"] == "Build.lua-":
            raise PermissionError(13, "Access is denied")
        return create_temp(**kwargs)

    monkeypatch.setattr(pobpatch, "NamedTemporaryFile", fail_for_build)
    with pytest.raises(pobpatch.PatchError, match="Access is denied"):
        pobpatch.apply_patch(pob, PATCH)
    assert file_bytes(pob) == before and not list(pob.rglob("*.poe2c-tmp"))


def test_patch_can_be_retried_when_second_file_is_locked(tmp_path, monkeypatch):
    pob = unpatched_pob(tmp_path / "pob", version="0.27.0")
    replace = pobpatch.os.replace

    def fail_for_build(src, dst):
        if dst.name == "Build.lua":
            raise PermissionError(13, "Access is denied")
        replace(src, dst)

    with monkeypatch.context() as scope:
        scope.setattr(pobpatch.os, "replace", fail_for_build)
        with pytest.raises(pobpatch.PatchError, match=r"Updated ImportTab\.lua\. Retry to finish"):
            pobpatch.apply_patch(pob)
    assert pobpatch.status(pob)["state"] == "partial"
    assert not list(pob.rglob("*.poe2c-tmp"))
    assert pobpatch.apply_patch(pob)["status"]["state"] == "applied"

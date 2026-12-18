from pathlib import Path

from poe2c import pobpatch

REPO = Path(__file__).resolve().parent.parent
PATCH = REPO / "tools" / "patches" / pobpatch.PATCH_NAME


def make_pob(base: Path, version: str = "0.26.0", fixes: tuple[str, ...] = ("quest_rewards", "skill_weapon_set",
             "stats_weapon_set")) -> Path:
    """A PoB folder whose two patched files hold the markers of the given fixes."""
    base.mkdir(parents=True, exist_ok=True)
    (base / "manifest.xml").write_text(
        f'<?xml version="1.0"?><PoBVersion><Version branch="master" number="{version}" platform="win32"/></PoBVersion>',
        encoding="utf-8")
    files: dict[str, list[str]] = {"Classes/ImportTab.lua": ["-- PoB"], "Modules/Build.lua": ["-- PoB"]}
    for fix_id, _label, rel, marker in pobpatch.FIXES:
        if fix_id in fixes:
            files[rel].append("\t" + marker)
    for rel, lines in files.items():
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return base


def test_every_marker_is_a_line_the_patch_adds():
    added = [line[1:] for line in PATCH.read_text(encoding="utf-8").splitlines()
             if line.startswith("+") and not line.startswith("+++")]
    for fix_id, _label, rel, marker in pobpatch.FIXES:
        assert any(marker in line for line in added), fix_id
        assert f"b/POB/{rel}" in PATCH.read_text(encoding="utf-8"), rel


def test_patched_pob_is_applied(tmp_path):
    out = pobpatch.status(make_pob(tmp_path / "pob"))
    assert out["state"] == "applied" and out["pob_version"] == "0.26.0" and out["version_matches"]
    assert all(f["applied"] for f in out["fixes"]) and "apply" not in out


def test_updated_pob_without_the_patch_is_missing(tmp_path):
    pob = make_pob(tmp_path / "pob", version="0.27.0", fixes=())
    out = pobpatch.status(pob, PATCH)
    assert out["state"] == "missing" and out["version_matches"] is False
    assert out["apply"] == {"cwd": str(pob), "command": f'git apply -p2 "{PATCH}"'}


def test_some_fixes_is_partial(tmp_path):
    out = pobpatch.status(make_pob(tmp_path / "pob", fixes=("quest_rewards",)))
    assert out["state"] == "partial"
    assert [f["id"] for f in out["fixes"] if not f["applied"]] == ["skill_weapon_set", "stats_weapon_set"]


def test_portable_pob_in_the_repo_is_patched_from_the_repo_root(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tools" / "patches").mkdir(parents=True)
    (repo / "tools" / "patches" / pobpatch.PATCH_NAME).write_text("", encoding="utf-8")
    pob = make_pob(repo / "POB", fixes=())
    out = pobpatch.status(pob)
    assert out["apply"] == {"cwd": str(repo), "command": f"git apply tools/patches/{pobpatch.PATCH_NAME}"}


def test_unknown_patch_location_shows_a_placeholder(tmp_path):
    cmd = pobpatch.apply_command(tmp_path / "pob", None)
    assert cmd["command"] == rf'git apply -p2 "<repo>\tools\patches\{pobpatch.PATCH_NAME}"'


def test_unreadable_file_is_reported_not_guessed(tmp_path):
    pob = make_pob(tmp_path / "pob")
    (pob / "Modules" / "Build.lua").unlink()
    out = pobpatch.status(pob)
    assert out["state"] == "partial"
    assert [f["applied"] for f in out["fixes"]] == [True, True, None]
    assert len(out["errors"]) == 1 and "Modules/Build.lua" in out["errors"][0]


def test_missing_manifest_gives_no_version(tmp_path):
    pob = make_pob(tmp_path / "pob")
    (pob / "manifest.xml").unlink()
    out = pobpatch.status(pob)
    assert out["pob_version"] is None and out["version_matches"] is False and out["state"] == "applied"


def test_no_pob_folder():
    assert pobpatch.status(None)["state"] == "no_pob"

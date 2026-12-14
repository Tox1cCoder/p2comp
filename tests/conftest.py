import zipfile
from pathlib import Path

import pytest

from poe2c import db, gamedata

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
SAMPLE_ZIP = SAMPLES / "[1.0] Ice Shot Deadeye Leveling Guide by Fubgun.zip"
SAMPLE_BUILDS = sorted(SAMPLES.glob("*.build"))
# The guide download is third-party content and is not committed; see samples/README.md.
# Either the zip or its extracted .build files will do.
needs_sample = pytest.mark.skipif(not SAMPLE_ZIP.is_file() and not SAMPLE_BUILDS,
                                  reason=f"sample build not present: {SAMPLE_ZIP.name}")


@pytest.fixture(scope="session")
def sample_zip(tmp_path_factory) -> Path:
    if SAMPLE_ZIP.is_file():
        return SAMPLE_ZIP
    rebuilt = tmp_path_factory.mktemp("sample") / SAMPLE_ZIP.name
    with zipfile.ZipFile(rebuilt, "w") as zf:
        for p in SAMPLE_BUILDS:
            zf.write(p, p.name)
    return rebuilt

# A tiny slice of Path of Building data, enough to resolve a few ids from the sample build.
GEMS_LUA = """return {
	["Metadata/Items/Gems/SkillGemIceShot"] = { name = "Ice Shot", gameId = "Metadata/Items/Gem/SkillGemIceShot", gemType = "Attack", tagString = "Projectile, Cold" },
	["Metadata/Items/Gems/SkillGemRapidAttacksSupportTwo"] = { name = "Rapid Attacks II", gameId = "Metadata/Items/Gems/SupportGemMartialTempoTwo", gemType = "Support", gemFamily = "Rapid Attacks", tagString = "Attack" },
	["Metadata/Items/Gems/SkillGemRapidAttacksSupport"] = { name = "Rapid Attacks I", gameId = "Metadata/Items/Gems/SupportGemMartialTempo", gemType = "Support", gemFamily = "Rapid Attacks", tagString = "Attack" },
}"""
TREE_LUA = """return {
	classes = { [1] = { name = "Ranger", ascendancies = { [1] = { id = "Deadeye", name = "Deadeye" }, [2] = { id = "Pathfinder", name = "Pathfinder" } } } },
	nodes = {
		[16142] = { name = "Deep Freeze", isNotable = true, skill = 16142, stats = { [1] = "20% increased Freeze Buildup" }, stringId = "cold48" },
		[63888] = { name = "Attribute", isAttribute = true, skill = 63888, stats = { [1] = "+5 to any Attribute" }, stringId = "attributes29" },
		[46990] = { name = "Endless Munitions", isNotable = true, ascendancyName = "Deadeye", skill = 46990, stats = { [1] = "Skills fire an additional Projectile" }, stringId = "AscendancyRanger1Notable1" },
	},
}"""


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2C_HOME", str(tmp_path))
    c = db.connect()
    gamedata.load(c, gamedata.Sources(gems_lua=GEMS_LUA, tree_lua=TREE_LUA, origin="test", tree_version="1_0"))
    yield c
    c.close()

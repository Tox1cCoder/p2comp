import pytest

from poe2c import luadata


def test_parses_pob_style_data():
    text = """-- generated
--[[ block
comment ]]
return {
	["Metadata/Items/Gems/SkillGemIceShot"] = {
		name = "Ice Shot",
		tags = { attack = true, cold = true, },
		reqDex = 100,
		order = { 1, 0 },
		weight = -1.5,
		quote = "say \\"hi\\"\\n",
		long = [[raw \\n text]],
		missing = nil,
	},
	[16142]={
		stats={
			[1]="20% increased Freeze Buildup",
			[2]="Enemies Frozen by you have -8% to Cold Resistance"
		},
		stringId="cold48"
	},
}
"""
    data = luadata.loads(text)
    gem = data["Metadata/Items/Gems/SkillGemIceShot"]
    assert gem["name"] == "Ice Shot"
    assert gem["tags"] == {"attack": True, "cold": True}
    assert gem["order"] == [1, 0]
    assert gem["weight"] == -1.5
    assert gem["quote"] == 'say "hi"\n'
    assert gem["long"] == "raw \\n text"
    assert gem["missing"] is None
    node = data[16142]
    assert node["stats"] == ["20% increased Freeze Buildup", "Enemies Frozen by you have -8% to Cold Resistance"]
    assert node["stringId"] == "cold48"


def test_rejects_code():
    with pytest.raises(luadata.LuaDataError):
        luadata.loads("return { x = foo(1) }")

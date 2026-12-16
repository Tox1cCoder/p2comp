import math

import pytest

from poe2c import character, db, gamedata, passivemap, pobapp


def tree_with_geometry():
    """Two groups; a start node, a chain of small nodes to a notable, and a side branch."""
    def node(skill, group, orbit, index, name, **kw):
        return {"skill": skill, "group": group, "orbit": orbit, "orbitIndex": index, "name": name,
                "stringId": f"n{skill}", **kw}
    nodes = {
        1: node(1, 1, 0, 0, "Start", classesStart=["Ranger"], connections=[{"id": 2}, {"id": 5}]),
        2: node(2, 2, 1, 0, "Small A", connections=[{"id": 1}, {"id": 3}]),
        3: node(3, 2, 1, 1, "Small B", connections=[{"id": 2}, {"id": 4}]),
        4: node(4, 2, 1, 2, "Big", isNotable=True, stats=["10% more"], connections=[{"id": 3}]),
        5: node(5, 1, 1, 1, "Side", connections=[{"id": 1}, {"id": 6}]),
        6: node(6, 1, 1, 2, "Side Big", isNotable=True, connections=[{"id": 5}]),
        7: node(7, 1, 0, 0, "Asc", ascendancyName="Deadeye", connections=[{"id": 1}]),
    }
    return {
        "groups": [{"x": 0, "y": 0}, {"x": 1000, "y": 0}],
        "constants": {"orbitRadii": [0, 100], "orbitAnglesByOrbit": [[0], [0, math.pi / 2, math.pi]]},
        "nodes": nodes,
    }


def test_layout_positions_links_and_skips_ascendancy():
    lay = passivemap.build_layout(tree_with_geometry(), gamedata._passive_kind)
    by_id = {n[0]: n for n in lay["nodes"]}
    assert set(by_id) == {1, 2, 3, 4, 5, 6}  # ascendancy node left out
    assert by_id[2][1:3] == [1000, -100]  # orbit 1, angle 0: straight up from the group centre
    assert by_id[3][1:3] == [1100, 0]     # angle pi/2: to the right
    assert by_id[4][3] == passivemap.KIND_CODES["notable"] and by_id[4][8] == "10% more"
    assert by_id[1][3] == passivemap.KIND_CODES["class_start"]
    assert [1, 7] not in lay["edges"] and [2, 3] in [list(e) for e in lay["edges"]]


def test_layout_needs_geometry():
    assert passivemap.build_layout({"nodes": {}}, gamedata._passive_kind) is None


def test_allocation_order_finishes_a_branch_before_the_next():
    lay = passivemap.build_layout(tree_with_geometry(), gamedata._passive_kind)
    adj = {}
    for a, b in lay["edges"]:
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    order = passivemap.allocation_order(adj, have={1}, targets={2, 3, 4, 5, 6}, big={4, 6})
    assert order == [5, 6, 2, 3, 4]  # nearest notable first (2 steps), then the 3-step branch
    # Every step touches something already allocated.
    have = {1}
    for n in order:
        assert adj[n] & have
        have.add(n)


def test_allocation_order_puts_unreachable_last():
    adj = {1: {2}, 2: {1}, 9: set()}
    assert passivemap.allocation_order(adj, have={1}, targets={2, 9}, big=set()) == [2, 9]


def test_plan_without_map_asks_for_game_data(conn):
    with pytest.raises(LookupError, match="update the game data"):
        passivemap.layout(conn)


def map_guide(conn, owners):
    tree = tree_with_geometry()
    passivemap.save_layout(conn, passivemap.build_layout(tree, gamedata._passive_kind))
    for skill, node in tree["nodes"].items():
        conn.execute("INSERT INTO passives(string_id, skill, kind, name) VALUES(?, ?, ?, ?)",
                     (node["stringId"], skill, gamedata._passive_kind(node), node["name"]))
    stage = {"passives": [{"id": f"n{n}", "weapon_set": ws} for n, ws in owners.items()]}
    conn.execute("INSERT INTO builds(id, title, content_hash, imported_at) VALUES(1, 'Guide', 'abc', 'today')")
    conn.execute("INSERT INTO build_stages VALUES(1, 0, 'First', 1, 20, ?)", (db.pack(stage),))


def test_plan_separates_shared_and_weapon_sets(conn):
    map_guide(conn, {1: 0, 2: 0, 3: 1, 4: 1, 5: 2, 6: 2, 7: 0})
    character.import_source(conn, """<PathOfBuilding2><Build level="10"/>
        <Tree activeSpec="1"><Spec nodes="1,2,3,5,7">
        <WeaponSet1 nodes="3"/><WeaponSet2 nodes="5"/>
        </Spec></Tree></PathOfBuilding2>""", "Hero")
    p = passivemap.plan(conn, 0, character="Hero")
    assert p["owners"]["yours"] == {1: 0, 2: 0, 3: 1, 5: 2}
    assert p["points"]["yours"] == {"normal": 2, "shared": 1, "weapon_sets": {"1": 1, "2": 1}}
    assert p["points"]["guide"] == {"normal": 3, "shared": 1, "weapon_sets": {"1": 2, "2": 2}}
    assert p["order"] == p["next"] == [4, 6]
    assert p["points_to_take"] == 1
    assert [s["weapon_set"] for s in p["steps"]] == [1, 2]
    assert not p["mismatch"]


def test_plan_identifies_changed_owners_and_disallows_cross_set_steps(conn):
    map_guide(conn, {1: 0, 2: 0, 3: 2, 5: 2, 6: 2})
    character.import_source(conn, """<PathOfBuilding2><Build level="10"/>
        <Tree activeSpec="1"><Spec nodes="1,2,5"><WeaponSet1 nodes="2"/></Spec></Tree>
        </PathOfBuilding2>""", "Hero")
    p = passivemap.plan(conn, 0, character="Hero")
    assert p["mismatch"] == [2, 5]
    assert p["extra"] == []
    assert p["next"] == [6]
    assert p["order"] == [6, 3]


def test_plan_from_scratch_splits_shared_and_specific_steps(conn):
    map_guide(conn, {1: 0, 2: 0, 3: 1, 4: 1})
    p = passivemap.plan(conn, 0)
    assert p["next"] == [2]
    assert p["order"] == [2, 3, 4]
    assert [(s["weapon_set"], s["points"]) for s in p["steps"]] == [(0, 1), (1, 2)]
    assert p["points_to_take"] == 3


def test_find_pob_next_to_portable_builds_folder(conn, tmp_path, monkeypatch):
    for env in ("APPDATA", "LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        monkeypatch.delenv(env, raising=False)
    (tmp_path / "POB" / "Builds").mkdir(parents=True)
    from poe2c import character
    character.configure(conn, None, tmp_path / "POB" / "Builds")
    assert pobapp.find_exe(conn) is None
    exe = tmp_path / "POB" / "Path of Building-PoE2.exe"
    exe.write_bytes(b"MZ")
    assert pobapp.find_exe(conn) == exe
    with pytest.raises(ValueError):
        pobapp.set_exe(conn, tmp_path / "missing.exe")

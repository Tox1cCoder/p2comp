-- poe2c: run Path of Building (PoE2)'s calculation engine without its window.
--
-- Loaded by pobworker.py into LuaJIT (PoB's own lua51.dll) inside a separate process. The PoB
-- install is only read: its user folder is redirected to a temporary directory (so PoB's own
-- Settings.xml and login token are never loaded), file writes inside the install are refused,
-- and builds are loaded from XML text in memory, never from or to PoB's Builds folder.
--
-- Called as chunk(pobDir, userDir); afterwards pobworker calls poe2c_handle(jsonRequest) and gets
-- a JSON string back. Requests: info, load, set_main, evaluate, parse_items.

local POB_DIR, USER_DIR = ...
POB_DIR = (POB_DIR or "."):gsub("\\", "/"):gsub("/$", "")
USER_DIR = (USER_DIR or "."):gsub("\\", "/"):gsub("/$", "")

package.path = POB_DIR .. "/lua/?.lua;" .. POB_DIR .. "/lua/?/init.lua;" .. POB_DIR .. "/?.lua;" .. package.path
package.cpath = POB_DIR .. "/?.dll;" .. package.cpath

local log = { }
local function note(fmt, ...)
	local ok, text = pcall(string.format, fmt, ...)
	log[#log + 1] = ok and text or tostring(fmt)
	if #log > 200 then table.remove(log, 1) end
end

-- ------------------------------------------------------------------ file system guard

local function norm(path)
	path = tostring(path or ""):gsub("\\", "/")
	if not path:match("^%a:") and not path:match("^/") then
		path = POB_DIR .. "/" .. path
	end
	return path:lower()
end
local userPrefix = norm(USER_DIR) .. "/"
local function writable(path)
	return norm(path):sub(1, #userPrefix) == userPrefix
end

local rawOpen, rawRemove, rawRename = io.open, os.remove, os.rename
io.open = function(path, mode)
	mode = mode or "r"
	if mode:find("[wa+]") and not writable(path) then
		note("refused write: %s", tostring(path))
		return nil, "poe2c: writes outside the temporary folder are disabled"
	end
	return rawOpen(path, mode)
end
os.remove = function(path)
	if not writable(path) then return nil, "poe2c: refused" end
	return rawRemove(path)
end
os.rename = function(a, b)
	if not (writable(a) and writable(b)) then return nil, "poe2c: refused" end
	return rawRename(a, b)
end
os.execute = function() return nil end
io.popen = nil
print = function(...) note("%s", table.concat({ ... }, " ")) end

-- ------------------------------------------------------------------ SimpleGraphic stand-ins

local callbackTable = { }
local mainObject
function runCallback(name, ...)
	if callbackTable[name] then
		return callbackTable[name](...)
	elseif mainObject and mainObject[name] then
		return mainObject[name](mainObject, ...)
	end
end
function SetCallback(name, func) callbackTable[name] = func end
function GetCallback(name) return callbackTable[name] end
function SetMainObject(obj) mainObject = obj end

local imageHandleClass = { }
imageHandleClass.__index = imageHandleClass
function NewImageHandle() return setmetatable({ }, imageHandleClass) end
function imageHandleClass:Load() self.valid = true end
function imageHandleClass:Unload() self.valid = false end
function imageHandleClass:IsValid() return self.valid end
function imageHandleClass:SetLoadingPriority() end
function imageHandleClass:ImageSize() return 1, 1 end

function RenderInit() end
function GetScreenSize() return 1920, 1080 end
function GetVirtualScreenSize() return 1920, 1080 end
function GetScreenScale() return 1 end
function GetDPIScaleOverridePercent() return 0 end
function SetDPIScaleOverridePercent() end
function SetClearColor() end
function SetDrawLayer() end
function SetViewport() end
function SetDrawColor() end
function DrawImage() end
function DrawImageQuad() end
function DrawString() end
function DrawStringWidth() return 1 end
function DrawStringCursorIndex() return 0 end
function StripEscapes(text) return (text:gsub("%^%d", ""):gsub("%^x%x%x%x%x%x%x", "")) end
function GetAsyncCount() return 0 end
function NewFileSearch() return nil end
function SetWindowTitle() end
function GetCursorPos() return 0, 0 end
function SetCursorPos() end
function ShowCursor() end
function IsKeyDown() return false end
function Copy() end
function Paste() return "" end
function Deflate() return "" end
function Inflate() return "" end
local clock0 = os.clock()
function GetTime() return math.floor((os.clock() - clock0) * 1000) end
function GetScriptPath() return POB_DIR end
function GetRuntimePath() return POB_DIR .. "/runtime-not-used" end
function GetUserPath() return USER_DIR end
function GetWorkDir() return POB_DIR end
function SetWorkDir() end
function MakeDir(path)
	if writable(path) then
		local ok = rawOpen(path .. "/.probe", "w")  -- folders under the temp dir are not needed
		if ok then ok:close(); rawRemove(path .. "/.probe") end
	end
	return true
end
function RemoveDir() return true end
function LaunchSubScript() return nil end
function AbortSubScript() end
function IsSubScriptRunning() return false end
function ConPrintf(fmt, ...) note(fmt, ...) end
function ConPrintTable() end
function ConExecute() end
function ConClear() end
function SpawnProcess() end
function OpenURL() end
function SetProfiling() end
function Restart() end
function Exit() end
function TakeScreenshot() end
function GetCloudProvider() return nil, nil, nil end

function LoadModule(fileName, ...)
	if not fileName:match("%.lua$") then fileName = fileName .. ".lua" end
	local func, err = loadfile(POB_DIR .. "/" .. fileName)
	if not func then error("LoadModule() error loading '" .. fileName .. "': " .. tostring(err)) end
	return func(...)
end
function PCall(func, ...)
	local ret = { pcall(func, ...) }
	if ret[1] then
		table.remove(ret, 1)
		return nil, unpack(ret)
	end
	return ret[2]
end
function PLoadModule(fileName, ...)
	if not fileName:match("%.lua$") then fileName = fileName .. ".lua" end
	local func, err = loadfile(POB_DIR .. "/" .. fileName)
	if not func then error("PLoadModule() error loading '" .. fileName .. "': " .. tostring(err)) end
	return PCall(func, ...)
end

local rawRequire = require
function require(name)
	if name == "lcurl.safe" or name == "lua-profiler" then return nil end  -- no network, no profiler
	return rawRequire(name)
end

arg = { }

-- PoB opens files relative to its folder (io.open("TreeData/..."), xml.LoadXMLFile("manifest.xml")).
local guardedOpen = io.open
io.open = function(path, mode)
	path = tostring(path)
	if not path:match("^%a:") and not path:match("^[/\\]") then path = POB_DIR .. "/" .. path end
	return guardedOpen(path, mode)
end
local rawLines = io.lines
io.lines = function(path, ...)
	if path and not tostring(path):match("^%a:") then path = POB_DIR .. "/" .. path end
	return rawLines(path, ...)
end
local rawLoadfile = loadfile
loadfile = function(path, ...)
	if path and not tostring(path):match("^%a:") and not tostring(path):match("^/") then path = POB_DIR .. "/" .. path end
	return rawLoadfile(path, ...)
end
local rawDofile = dofile
dofile = function(path)
	if path and not tostring(path):match("^%a:") then path = POB_DIR .. "/" .. path end
	return rawDofile(path)
end

-- ------------------------------------------------------------------ start PoB

local startClock = os.clock()
dofile("Launch.lua")
local launch = mainObject
launch.continuousIntegrationMode = false
runCallback("OnInit")
runCallback("OnFrame")
local initError = launch.promptMsg
local initSeconds = os.clock() - startClock

local json = rawRequire("dkjson")

-- ------------------------------------------------------------------ helpers

local function finite(v)
	if type(v) ~= "number" then return v end
	if v ~= v or v == math.huge or v == -math.huge then return nil end
	return v
end

local function build() return launch.main.modes["BUILD"] end

local function socketGroupName(group)
	if not group then return nil end
	if group.displayLabel then return StripEscapes(group.displayLabel) end
	if group.label and group.label ~= "" then return group.label end
	return nil
end

local function skillParts(group)
	local out = { }
	local active = group and group.displaySkillList and group.displaySkillList[group.mainActiveSkill or 1]
	local effect = active and active.activeEffect
	if effect and effect.grantedEffect and effect.grantedEffect.parts then
		for i, part in ipairs(effect.grantedEffect.parts) do
			out[#out + 1] = { index = i, name = part.name }
		end
	end
	return out, effect
end

-- Main skill description used to check that results are for the skill the player chose.
local function mainSkillInfo(b)
	local groups = b.skillsTab.socketGroupList
	local group = groups[b.mainSocketGroup]
	local parts, effect = skillParts(group)
	local info = {
		socket_group = b.mainSocketGroup,
		group_label = socketGroupName(group),
		enabled = group and group.enabled ~= false or false,
		skill = effect and effect.grantedEffect and effect.grantedEffect.name or nil,
		skill_id = effect and effect.grantedEffect and effect.grantedEffect.id or nil,
		active_skill_index = group and group.mainActiveSkill or nil,
		skill_part = effect and effect.srcInstance and effect.srcInstance.skillPart or nil,
		parts = parts,
	}
	if effect and effect.srcInstance and info.skill_part and parts[info.skill_part] then
		info.skill_part_name = parts[info.skill_part].name
	end
	return info
end

local function socketGroups(b)
	local out = { }
	for i, group in ipairs(b.skillsTab.socketGroupList) do
		local skills = { }
		for j, active in ipairs(group.displaySkillList or { }) do
			local ge = active.activeEffect and active.activeEffect.grantedEffect
			skills[#skills + 1] = { index = j, name = ge and ge.name or "?", id = ge and ge.id or nil }
		end
		local gems = { }
		for _, gem in ipairs(group.gemList or { }) do
			gems[#gems + 1] = { name = gem.nameSpec, level = gem.level, quality = gem.quality, enabled = gem.enabled ~= false }
		end
		out[#out + 1] = {
			index = i, label = socketGroupName(group), slot = group.slot, enabled = group.enabled ~= false,
			source = group.source, skills = skills, gems = gems,
			main_active_skill = group.mainActiveSkill,
		}
	end
	return out
end

local OUTPUT_KEYS = {
	"TotalDPS", "CombinedDPS", "FullDPS", "AverageHit", "AverageDamage", "Speed", "HitSpeed", "HitChance",
	"CritChance", "CritMultiplier", "TotalDot", "TotalDotDPS", "WithBleedDPS", "WithIgniteDPS", "WithPoisonDPS",
	"Life", "LifeUnreserved", "LifeRegenRecovery", "Mana", "ManaUnreserved", "ManaRegenRecovery",
	"EnergyShield", "EnergyShieldRegenRecovery", "Spirit", "SpiritUnreserved", "Ward",
	"Armour", "Evasion", "EvadeChance", "MeleeEvadeChance", "ProjectileEvadeChance", "BlockChance", "SpellBlockChance",
	"DeflectChance", "PhysicalDamageReduction",
	"FireResist", "ColdResist", "LightningResist", "ChaosResist",
	"FireResistOverCap", "ColdResistOverCap", "LightningResistOverCap", "ChaosResistOverCap",
	"FireResistTotal", "ColdResistTotal", "LightningResistTotal", "ChaosResistTotal",
	"Str", "Dex", "Int", "ReqStr", "ReqDex", "ReqInt",
	"TotalEHP", "PhysicalMaximumHitTaken", "FireMaximumHitTaken", "ColdMaximumHitTaken",
	"LightningMaximumHitTaken", "ChaosMaximumHitTaken",
	"MovementSpeedMod", "ManaCost", "ManaPerSecondCost", "LifeCost",
}

local function pickOutput(output)
	local out = { }
	for _, key in ipairs(OUTPUT_KEYS) do
		local v = output[key]
		if type(v) == "number" then out[key] = finite(v) end
	end
	if type(output.MainHand) == "table" and type(output.MainHand.Accuracy) == "number" then
		out.MainHandAccuracy = finite(output.MainHand.Accuracy)
	end
	return out
end

-- Every stat PoB itself would save for this build (BuildDisplayStats), for validation against a save.
local function displayStatsOutput(b, output, env)
	local out = { }
	local flags = env and env.player and env.player.mainSkill and env.player.mainSkill.activeEffect
		and env.player.mainSkill.activeEffect.statSet and env.player.mainSkill.activeEffect.statSet.skillFlags or { }
	for _, statData in ipairs(b.displayStats or { }) do
		if statData.stat and statData.stat ~= "SkillDPS" and (not statData.flag or flags[statData.flag]) then
			local name = statData.stat .. (statData.childStat or "")
			local v = output[statData.stat]
			if v ~= nil and statData.childStat then v = type(v) == "table" and v[statData.childStat] or nil end
			if type(v) == "number" and out[name] == nil then out[name] = finite(v) end
		end
	end
	for _, stat in ipairs(b.extraSaveStats or { }) do
		local v = output[stat]
		if type(v) == "number" and out[stat] == nil then out[stat] = finite(v) end
	end
	return out
end

local function configSummary(b)
	local input = b.configTab.input or { }
	local keep = { }
	for k, v in pairs(input) do
		if type(v) ~= "table" then keep[k] = v end
	end
	return keep
end

-- ------------------------------------------------------------------ items

local function newItem(text)
	local ok, item = pcall(function() return new("Item"):Item(text) end)
	if not ok then return nil, tostring(item) end
	if not item or not item.base then return nil, "Path of Building does not recognise this item's base type" end
	item:NormaliseQuality()
	item:BuildModList()
	return item
end

local function modLines(item)
	local out = { }
	local function add(list, kind)
		for _, line in ipairs(list or { }) do
			out[#out + 1] = {
				kind = kind, line = StripEscapes(line.line or ""),
				supported = not line.extra and (line.modList == nil or #line.modList > 0),
				unparsed = line.extra and StripEscapes(tostring(line.extra)) or nil,
				variant_excluded = (line.variantList and item.variant and not line.variantList[item.variant]) or nil,
			}
		end
	end
	add(item.enchantModLines, "enchant")
	add(item.runeModLines, "rune")
	add(item.implicitModLines, "implicit")
	add(item.explicitModLines, "explicit")
	return out
end

local function describeItem(item)
	local req = item.requirements or { }
	local slot = item.GetPrimarySlot and item:GetPrimarySlot() or nil
	return {
		name = item.name, title = item.title, base = item.baseName, type = item.type,
		sub_type = item.base and item.base.subType or nil, rarity = item.rarity,
		primary_slot = slot, two_handed = item.base and item.base.tags and item.base.tags.twohand and true or false,
		level_req = req.level, str_req = req.strMod or req.str, dex_req = req.dexMod or req.dex, int_req = req.intMod or req.int,
		corrupted = item.corrupted or false, quality = item.quality,
		mods = modLines(item),
	}
end

-- Equipped item per slot (active item set), with the text PoB would save for it.
local function equipped(b)
	local out = { }
	for _, slot in ipairs(b.itemsTab.orderedSlots) do
		local id = slot.selItemId
		if id and id ~= 0 and not slot.nodeId then
			local item = b.itemsTab.items[id]
			if item then
				out[#out + 1] = { slot = slot.slotName, item_id = id, name = item.name, weapon_set = slot.weaponSet }
			end
		end
	end
	return out
end

-- Run the calculator like PoB's own item tooltips do (Calcs.getMiscCalculator without an override):
-- a fresh environment every time, so nothing carries over between evaluations.
local calcs
local function calculate(b)
	calcs = calcs or b.calcsTab.calcs
	local env, cachedPlayerDB, cachedEnemyDB, cachedMinionDB = calcs.initEnv(b, "CALCULATOR", { })
	env.triggerSourceCache = { }
	calcs.perform(env)
	local output = env.player.output
	local fullDPS = calcs.calcFullDPS(b, "CALCULATOR", { }, { cachedPlayerDB = cachedPlayerDB, cachedEnemyDB = cachedEnemyDB, cachedMinionDB = cachedMinionDB, env = nil, triggerSourceCache = env.triggerSourceCache })
	-- Same as calcs.buildOutput: FullDPS is the sum over skills marked "Include in Full DPS" (0 if none).
	output.FullDPS = fullDPS.combinedDPS
	output.FullDotDPS = fullDPS.TotalDotDPS
	output.SkillDPSCount = #fullDPS.skills
	return output, env
end

local function unmetRequirements(output, env)
	local out = { }
	for _, attr in ipairs({ "Str", "Dex", "Int" }) do
		local have, need = output[attr], output["Req" .. attr]
		if type(have) == "number" and type(need) == "number" and need > have then
			out[#out + 1] = { attribute = attr, have = have, need = need }
		end
	end
	return out
end

-- Put items in slots for one calculation, then put everything back.
local function withReplacements(b, replacements, fn)
	local itemsTab = b.itemsTab
	local saved, added, problems = { }, { }, { }
	local nextId = 1000000
	for _, rep in ipairs(replacements or { }) do
		local slot = itemsTab.slots[rep.slot]
		if not slot then
			problems[#problems + 1] = { slot = rep.slot, reason = "unknown_slot" }
		else
			local item
			if rep.text then
				local err
				item, err = newItem(rep.text)
				if not item then problems[#problems + 1] = { slot = rep.slot, reason = "item_not_parsed", detail = err } end
			end
			if item or rep.empty then
				local id = 0
				if item then
					nextId = nextId + 1
					item.id = nextId
					itemsTab.items[nextId] = item
					added[#added + 1] = nextId
					id = nextId
				end
				local setEntry = itemsTab.activeItemSet and itemsTab.activeItemSet[rep.slot]
				saved[#saved + 1] = { slot = slot, selItemId = slot.selItemId, setEntry = setEntry, setSel = setEntry and setEntry.selItemId }
				slot.selItemId = id
				if setEntry then setEntry.selItemId = id end
			end
		end
	end
	-- Validity in the new combination (a quiver needs a bow in the main hand, and so on).
	for _, rep in ipairs(replacements or { }) do
		local slot = itemsTab.slots[rep.slot]
		local item = slot and itemsTab.items[slot.selItemId]
		if item and slot.selItemId >= 1000000 then
			if not itemsTab:IsItemValidForSlot(item, rep.slot) then
				problems[#problems + 1] = { slot = rep.slot, reason = "not_valid_for_slot", item = item.name }
			end
			local need = item.requirements and item.requirements.level
			if need and b.characterLevel and need > b.characterLevel then
				problems[#problems + 1] = { slot = rep.slot, reason = "level_too_low", need = need, have = b.characterLevel }
			end
		end
	end
	local ok, a, b2 = pcall(fn, problems)
	for i = #saved, 1, -1 do
		local s = saved[i]
		s.slot.selItemId = s.selItemId
		if s.setEntry then s.setEntry.selItemId = s.setSel end
	end
	for _, id in ipairs(added) do itemsTab.items[id] = nil end
	if not ok then error(a, 0) end
	return a, b2
end

-- ------------------------------------------------------------------ requests

local handlers = { }

function handlers.info()
	local man = { }
	local xml = rawRequire("xml")
	local manXML = xml.LoadXMLFile(POB_DIR .. "/manifest.xml")
	if manXML and manXML[1] then
		for _, node in ipairs(manXML[1]) do
			if type(node) == "table" and node.elem == "Version" then
				man = { number = node.attrib.number, branch = node.attrib.branch, platform = node.attrib.platform }
			end
		end
	end
	return { ok = true, version = man, lua = jit and jit.version or _VERSION, init_seconds = initSeconds,
		init_error = initError and StripEscapes(tostring(initError)) or nil, live_target = liveTargetVersion,
		latest_tree = latestTreeVersion }
end

function handlers.load(req)
	local t0 = os.clock()
	launch.main:SetMode("BUILD", false, req.name or "poe2c", req.xml)
	runCallback("OnFrame")
	local b = build()
	if launch.promptMsg then
		return { ok = false, error = "Path of Building reported: " .. StripEscapes(tostring(launch.promptMsg)) }
	end
	if not b or not b.calcsTab or not b.calcsTab.mainOutput then
		return { ok = false, error = "the build did not load (no calculation output)" }
	end
	local out = {
		ok = true, load_seconds = os.clock() - t0,
		level = b.characterLevel, class = b.spec and b.spec.curClassName, ascendancy = b.spec and b.spec.curAscendClassName,
		tree_version = b.spec and b.spec.treeVersion, target_version = b.targetVersion,
		main_skill = mainSkillInfo(b), socket_groups = socketGroups(b),
		equipped = equipped(b), config = configSummary(b),
		main_output = pickOutput(b.calcsTab.mainOutput),
	}
	if req.display_stats then
		out.display_stats = displayStatsOutput(b, b.calcsTab.mainOutput, b.calcsTab.mainEnv)
	end
	return out
end

-- Choose the main skill (socket group, active skill in the group, skill part) and recalculate.
function handlers.set_main(req)
	local b = build()
	local groups = b.skillsTab.socketGroupList
	if req.socket_group then
		if not groups[req.socket_group] then return { ok = false, error = "no such socket group" } end
		b.mainSocketGroup = req.socket_group
	end
	local group = groups[b.mainSocketGroup]
	if req.active_skill and group then
		if not (group.displaySkillList and group.displaySkillList[req.active_skill]) then
			return { ok = false, error = "no such active skill in the group" }
		end
		group.mainActiveSkill = req.active_skill
	end
	if req.skill_part and group then
		local active = group.displaySkillList[group.mainActiveSkill or 1]
		if active and active.activeEffect and active.activeEffect.srcInstance then
			active.activeEffect.srcInstance.skillPart = req.skill_part
		end
	end
	if req.config then
		for k, v in pairs(req.config) do b.configTab.input[k] = v end
		b.configTab:BuildModList()
	end
	b.buildFlag = true
	runCallback("OnFrame")
	return { ok = true, main_skill = mainSkillInfo(b), main_output = pickOutput(b.calcsTab.mainOutput), config = configSummary(b) }
end

-- Calculate the build with items put in slots. `sets` is a list of replacement lists; an empty
-- list is the build as saved (recalculated by the same engine).
function handlers.evaluate(req)
	local b = build()
	local results = { }
	for i, replacements in ipairs(req.sets or { { } }) do
		local t0 = os.clock()
		local ok, res = pcall(withReplacements, b, replacements, function(problems)
			for _, p in ipairs(problems) do
				if p.reason == "item_not_parsed" or p.reason == "unknown_slot" then
					-- Calculating anyway would report the unchanged build as if it had the new item.
					return { ok = false, error = "item could not be placed", problems = problems }
				end
				if p.reason == "not_valid_for_slot" then
					-- PoB would not let the item sit there (a ring as a helmet, a quiver without a bow):
					-- its calculation of such gear is meaningless and can fail.
					return { ok = false, error = "item not valid in this slot with this gear", problems = problems }
				end
			end
			local output, env = calculate(b)
			local r = { ok = true, output = pickOutput(output), unmet = unmetRequirements(output, env), problems = problems,
				main_skill = env.player.mainSkill and env.player.mainSkill.activeEffect and env.player.mainSkill.activeEffect.grantedEffect
					and env.player.mainSkill.activeEffect.grantedEffect.name or nil }
			if req.display_stats then r.display_stats = displayStatsOutput(b, output, env) end
			return r
		end)
		if not ok then res = { ok = false, error = tostring(res) } end
		res.seconds = os.clock() - t0
		results[i] = res
	end
	return { ok = true, results = results }
end

-- How PoB reads item texts: base, type, slot, requirements, and which mod lines it understands.
function handlers.parse_items(req)
	local out = { }
	for i, text in ipairs(req.texts or { }) do
		local item, err = newItem(text)
		out[i] = item and describeItem(item) or { error = err }
	end
	return { ok = true, items = out }
end

function poe2c_handle(text)
	local ok, res = xpcall(function()
		local req = json.decode(text)
		if type(req) ~= "table" or not handlers[req.cmd] then
			return { ok = false, error = "unknown request" }
		end
		if initError and req.cmd ~= "info" then
			return { ok = false, error = "Path of Building failed to start: " .. StripEscapes(tostring(initError)) }
		end
		return handlers[req.cmd](req)
	end, debug.traceback)
	if not ok then res = { ok = false, error = tostring(res) } end
	if type(res) == "table" and res.ok == false then res.log = log end
	log = { }
	return json.encode(res)
end

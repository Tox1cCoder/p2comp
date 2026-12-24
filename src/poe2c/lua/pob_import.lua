#@ SimpleGraphic
-- poe2c: let Path of Building (PoE2) import the character into its own save, without its window.
--
-- Started by pobimport.py as `"Path of Building-PoE2.exe" pob_import.lua <build> <character> <result>`.
-- This is PoB itself: its runtime, its code and its login. The script only does what the player does
-- by hand: open the save, Import "Passive Tree and Jewels" and "Items and Skills", Save, close.
-- The login token stays inside PoB: nothing here reads it, prints it or puts it in the result file.
--
-- The result file is JSON: {"ok": true, ...} or {"ok": false, "code": ..., "error": ...}.

local BUILD_PATH, CHARACTER, RESULT_PATH = arg[1], arg[2], arg[3]
arg = { }  -- PoB would take the first argument for a build link

local POB_DIR = GetRuntimePath():gsub("\\", "/"):gsub("/$", "")
SetWorkDir(POB_DIR)
-- PoB looks for its user folder from the script's folder: this script stands in for Launch.lua.
function GetScriptPath() return GetRuntimePath() end
-- The runtime loads modules from the script's folder too, so give it full paths.
local function inPobDir(name)
	return name:match("^%a:[/\\]") and name or POB_DIR .. "/" .. name
end
local loadModule, pLoadModule = LoadModule, PLoadModule
function LoadModule(name, ...) return loadModule(inPobDir(name), ...) end
function PLoadModule(name, ...) return pLoadModule(inPobDir(name), ...) end
package.path = POB_DIR .. "/?.lua;" .. POB_DIR .. "/lua/?.lua;" .. POB_DIR .. "/lua/?/init.lua;" .. package.path

local finished = false
local function finish(result)
	if finished then return end
	finished = true
	local json = require("dkjson")
	local file = io.open(RESULT_PATH, "w")
	if file then
		file:write(json.encode(result))
		file:close()
	end
	Exit()
end
local function fail(code, message)
	message = StripEscapes(tostring(message or ""))
	finish({ ok = false, code = code, error = message })
end

-- No window: the renderer is never started and drawing does nothing.
function RenderInit() end
function GetScreenSize() return 1920, 1080 end
function GetScreenScale() return 1 end
function GetDPIScaleOverridePercent() return 0 end
function SetDPIScaleOverridePercent() end
function SetWindowTitle() end
function SetForeground() end
function SetClearColor() end
function SetDrawLayer() end
function GetDrawLayer() return 0, 0 end
function SetViewport() end
function SetDrawColor() end
function GetDrawColor() return 1, 1, 1, 1 end
function DrawImage() end
function DrawImageQuad() end
function DrawString() end
function DrawStringWidth() return 1 end
function DrawStringCursorIndex() return 0 end
function StripEscapes(text) return (text:gsub("%^%d", ""):gsub("%^x%x%x%x%x%x%x", "")) end
function GetAsyncCount() return 0 end
function GetCursorPos() return 0, 0 end
function IsKeyDown() return false end
local imageHandle = { }
imageHandle.__index = imageHandle
function NewImageHandle() return setmetatable({ }, imageHandle) end
function imageHandle:Load() self.valid = true end
function imageHandle:Unload() self.valid = false end
function imageHandle:IsValid() return self.valid end
function imageHandle:IsLoading() return false end
function imageHandle:SetLoadingPriority() end
function imageHandle:ImageSize() return 1, 1 end
function OpenURL() end  -- never start a login in the browser from here

local chunk, loadErr = loadfile("Launch.lua")
if not chunk then
	fail("start_failed", loadErr)
	return
end
chunk()

function launch:CheckForUpdate() end
function launch:ApplyUpdate() fail("start_failed", "PoB has an update to install: open PoB once") end
-- PoB shows errors in its window; there is none, so they end the run.
function launch:ShowErrMsg(fmt, ...)
	local ok, text = pcall(string.format, fmt, ...)
	fail("pob_error", ok and text or fmt)
end

local function importTab() return main.modes["BUILD"].importTab end

-- What PoB's Import tab says after a failed request.
local function reportStatus(tab)
	local status = tab.charImportStatus
	if type(status) == "function" then status = status() end
	status = StripEscapes(tostring(status or ""))
	if tab.charImportMode == "AUTHENTICATION" then
		return fail("not_logged_in", status)
	elseif status:find("too fast", 1, true) then
		return fail("rate_limited", status)
	elseif status:find("404", 1, true) then
		return fail("character_not_found", status)
	elseif status:find("try again (", 1, true) and not status:find("Response code", 1, true) then
		return fail("network", status)
	end
	fail("import_failed", status)
end

-- PoB forgets the login whenever renewing it fails, also when the PC is only offline. The player did
-- not log out, so keep the saved login unless the server really refused it.
local function protectLogin()
	local downloadPage = launch.DownloadPage
	function launch:DownloadPage(url, callback, params)
		return downloadPage(self, url, function(response, errMsg)
			if errMsg and url:find("/oauth/token", 1, true) and not errMsg:match("^Response code: 40[01]") then
				function main:SaveSettings() end
				return fail("network", errMsg)
			end
			callback(response, errMsg)
		end, params)
	end
	for _, name in ipairs({ "PoEAPI", "ImportTab" }) do
		if not common.classes[name] then LoadModule("Classes/" .. name) end
	end
	-- A renewed login replaces the old one on the server: save it before the next request.
	local api = common.classes.PoEAPI
	local validateAuth = api.ValidateAuth
	function api:ValidateAuth(callback)
		return validateAuth(self, function(valid, renewed)
			if valid and renewed then self:UpdateMain() end
			callback(valid, renewed)
		end)
	end
	-- Opening a build checks the login twice; an expired one can be renewed only once.
	function common.classes.ImportTab:RefreshAuthStatus() end
end

local step = "opened"
local steps = { }

local function openSave()
	if main.errorReadingSettings then return fail("settings", "PoB could not read its Settings.xml") end
	protectLogin()
	main:SetMode("BUILD", BUILD_PATH, (BUILD_PATH:gsub("\\", "/"):match("([^/]+)%.xml$")))
end

function steps.opened()
	local build = main.modes["BUILD"]
	if main.mode ~= "BUILD" or build.dbFileName ~= BUILD_PATH or build.abortSave then
		return fail("open_failed", "PoB could not open the save")
	end
	if main.popups[1] then return fail("needs_player", "PoB asks something about this save: open it in PoB") end
	local tab = build.importTab
	-- DownloadCharacter reads the name from the selected entry; the character list itself is not needed.
	tab.controls.charSelect.list = { { label = CHARACTER, char = { name = CHARACTER } } }
	tab.controls.charSelect.selIndex = 1
	step = "download"
	tab:DownloadCharacter(function(char)
		if char.name ~= CHARACTER then return fail("import_failed", "PoB received another character") end
		tab:ImportPassiveTreeAndJewels(char)
		tab:ImportItemsAndSkills(char)
		step = "calculate"
	end)
end

function steps.download()
	-- DownloadCharacter leaves IMPORTING once the answer is in; on success the callback moved `step` on.
	local tab = importTab()
	if tab.charImportMode ~= "IMPORTING" then reportStatus(tab) end
end

function steps.calculate()
	local build = main.modes["BUILD"]
	if build.buildFlag then return end  -- the save records the stats PoB calculates for the new gear
	if build:SaveDBFile() then return fail("save_failed", "PoB could not write the save") end
	finish({ ok = true, level = build.characterLevel, class = build.spec and build.spec.curClassName,
		ascendancy = build.spec and build.spec.curAscendClassName })
end

-- The runtime's own frame loop needs the renderer, so everything runs inside OnInit: frames are run
-- here, and PoB's background scripts (its download code) run in place, answering on the next frame.
package.cpath = POB_DIR .. "/?.dll;" .. package.cpath
local answers, lastId = { }, 0
function LaunchSubScript(script, _, _, ...)
	local func, err = loadstring(script)
	lastId = lastId + 1
	local id = lastId
	local ret = func and { pcall(func, ...) } or { false, err }
	answers[#answers + 1] = function()
		if ret[1] then
			launch:OnSubFinished(id, unpack(ret, 2, table.maxn(ret)))
		else
			launch:OnSubError(id, tostring(ret[2]))
		end
	end
	return id
end

local pobInit = launch.OnInit
function launch:OnInit()
	pobInit(self)
	if not finished then
		local ok, err = pcall(openSave)
		if not ok then fail("pob_error", err) end
	end
	local deadline = GetTime() + 90000
	while not finished do
		if GetTime() > deadline then fail("timeout", "PoB did not finish: " .. step) end
		local answer = table.remove(answers, 1)
		if answer and not finished then answer() end
		if not finished then self:OnFrame() end
		if not finished then
			local ok, err = pcall(steps[step])
			if not ok then fail("pob_error", err) end
		end
	end
end

/* CloudSyncPanel.cpp
Copyright (c) 2026 by Endless Sky Contributors

Endless Sky is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version.

Endless Sky is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details.

You should have received a copy of the GNU General Public License along with
this program. If not, see <https://www.gnu.org/licenses/>.
*/

#include "CloudSyncPanel.h"

#include "AegisPlatinum.h"
#include "Color.h"
#include "DataFile.h"
#include "DataNode.h"
#include "DialogPanel.h"
#include "Files.h"
#include "GameData.h"
#include "PilotProfile.h"
#include "PlatformMonetization.h"
#include "PlayerInfo.h"
#include "Point.h"
#include "Screen.h"
#include "Ship.h"
#include "System.h"
#include "UI.h"
#include "shader/FillShader.h"
#include "text/Alignment.h"
#include "text/DisplayLabel.h"
#include "text/DisplayText.h"
#include "text/Font.h"
#include "text/FontSet.h"
#include "text/Format.h"
#include "text/Truncate.h"

#include <algorithm>
#include <cmath>
#include <sstream>

#ifdef __EMSCRIPTEN__
#include <emscripten.h>

extern "C" EMSCRIPTEN_KEEPALIVE void esOnCloudAsyncResult(void *cbPtr, int ok, const char *payload)
{
	if(!cbPtr)
		return;
	auto *fn = static_cast<std::function<void(bool, const std::string &)> *>(cbPtr);
	if(*fn)
		(*fn)(ok != 0, payload ? std::string(payload) : std::string());
	delete fn;
}
#endif

using namespace std;

namespace {
	// Minimal JSON field extractors (zero external dependencies).
	string JsonExtractString(const string &json, const string &key)
	{
		string pat = "\"" + key + "\"";
		size_t pos = json.find(pat);
		if(pos == string::npos)
			return "";
		pos = json.find(':', pos + pat.size());
		if(pos == string::npos)
			return "";
		pos = json.find_first_not_of(" \t\r\n", pos + 1);
		if(pos == string::npos || json[pos] != '"')
			return "";
		++pos;
		string out;
		while(pos < json.size())
		{
			char c = json[pos++];
			if(c == '\\' && pos < json.size())
			{
				char n = json[pos++];
				if(n == 'n') out.push_back('\n');
				else if(n == 'r') out.push_back('\r');
				else if(n == 't') out.push_back('\t');
				else out.push_back(n);
			}
			else if(c == '"')
				break;
			else
				out.push_back(c);
		}
		return out;
	}

	double JsonExtractNumber(const string &json, const string &key)
	{
		string pat = "\"" + key + "\"";
		size_t pos = json.find(pat);
		if(pos == string::npos)
			return 0.;
		pos = json.find(':', pos + pat.size());
		if(pos == string::npos)
			return 0.;
		pos = json.find_first_not_of(" \t\r\n", pos + 1);
		if(pos == string::npos)
			return 0.;
		char *endPtr = nullptr;
		return strtod(json.c_str() + pos, &endPtr);
	}

	bool JsonExtractBool(const string &json, const string &key)
	{
		string pat = "\"" + key + "\"";
		size_t pos = json.find(pat);
		if(pos == string::npos)
			return false;
		pos = json.find(':', pos + pat.size());
		if(pos == string::npos)
			return false;
		pos = json.find_first_not_of(" \t\r\n", pos + 1);
		if(pos == string::npos)
			return false;
		return json.compare(pos, 4, "true") == 0;
	}

	string EscapeJson(const string &s)
	{
		string out;
		out.reserve(s.size() + 8);
		for(char c : s)
		{
			if(c == '\\') out += "\\\\";
			else if(c == '"') out += "\\\"";
			else if(c == '\n') out += "\\n";
			else if(c == '\r') out += "\\r";
			else if(c == '\t') out += "\\t";
			else out.push_back(c);
		}
		return out;
	}

	string FormatBytes(int64_t bytes)
	{
		if(bytes <= 0)
			return "-";
		if(bytes < 1024)
			return to_string(bytes) + " B";
		return Format::Number(bytes / 1024., 1, false) + " KB";
	}
}



bool CloudSyncPanel::IsCloudAvailable()
{
#ifdef __EMSCRIPTEN__
	return EM_ASM_INT({
		var g = (typeof globalThis !== 'undefined') ? globalThis
			: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
		if (!g || !g.__esCloudBridge) return 0;
		return g.__esCloudBridge.isAvailable() ? 1 : 0;
	}) != 0;
#else
	return false;
#endif
}



CloudSyncPanel::CloudSyncPanel(PlayerInfo &player, string localFilePath, function<void()> onCloudRestored)
	: player(player), localFilePath(std::move(localFilePath)), onCloudRestored(std::move(onCloudRestored))
{
	slots[0].slotIndex = 0;
	slots[0].unlocked = true;
	slots[1].slotIndex = 1;
	slots[2].slotIndex = 2;

	RefreshLocalSummary();
	RefreshCloudState();
}



void CloudSyncPanel::RefreshLocalSummary()
{
	localSummary = LocalSummary();
	string pathToRead = localFilePath;
	if(pathToRead.empty() && player.Pilot() && !player.Pilot()->Files().empty())
		pathToRead = (Files::Saves() / player.Pilot()->Files().front().first).string();

	if(!pathToRead.empty() && Files::Exists(pathToRead))
	{
		localSummary.rawText = Files::Read(pathToRead);
		localSummary.exists = !localSummary.rawText.empty();
		localSummary.fileName = Files::Name(pathToRead);
		istringstream in(localSummary.rawText);
		DataFile data(in);
		for(const DataNode &node : data)
		{
			const string &key = node.Token(0);
			if(key == "pilot" && node.Size() >= 2)
			{
				string first = node.Token(1);
				string last = node.Size() >= 3 ? node.Token(2) : "";
				localSummary.pilotName = last.empty() ? first : CjkDisplay::FormatPilotName(first, last);
			}
			else if(key == "system" && node.Size() >= 2)
				localSummary.system = CjkDisplay::ObjectLabel("system", node.Token(1));
			else if(key == "play time" && node.Size() >= 2)
				localSummary.playTime = node.Value(1);
			else if(key == "account")
			{
				for(const DataNode &child : node)
					if(child.Token(0) == "credits" && child.Size() >= 2)
						localSummary.credits = child.Value(1);
			}
			else if(key == "ship" && localSummary.flagship.empty() && node.Size() >= 2)
				localSummary.flagship = CjkDisplay::ObjectLabel("ship", node.Token(1));
			else if(key == "date" && node.Size() >= 4)
			{
				localSummary.updatedAt = to_string(static_cast<int>(node.Value(3))) + "-"
					+ to_string(static_cast<int>(node.Value(2))) + "-"
					+ to_string(static_cast<int>(node.Value(1)));
			}
		}
	}
	else if(player.IsLoaded())
	{
		localSummary.exists = true;
		localSummary.pilotName = CjkDisplay::FormatPilotName(player.FirstName(), player.LastName());
		localSummary.fileName = player.FirstName() + " " + player.LastName() + ".txt";
		localSummary.credits = player.Accounts().Credits();
		localSummary.playTime = player.GetPlayTime();
		if(player.GetSystem())
			localSummary.system = CjkDisplay::ObjectLabel("system", player.GetSystem()->DisplayName());
		if(player.Flagship())
			localSummary.flagship = CjkDisplay::ObjectLabel("ship", player.Flagship()->DisplayModelName());
	}
}



void CloudSyncPanel::ParseSlotsJson(const string &json)
{
	auth.loggedIn = JsonExtractBool(json, "loggedIn");
	auth.provider = JsonExtractString(json, "provider");
	auth.username = JsonExtractString(json, "username");
	auth.uid = JsonExtractString(json, "uid");
	auth.hasBoundAccount = JsonExtractBool(json, "hasBoundAccount");

	size_t arrStart = json.find("\"slots\"");
	if(arrStart == string::npos)
		return;
	arrStart = json.find('[', arrStart);
	if(arrStart == string::npos)
		return;

	size_t pos = arrStart + 1;
	for(int i = 0; i < 3; ++i)
	{
		size_t objStart = json.find('{', pos);
		if(objStart == string::npos)
			break;
		size_t objEnd = json.find('}', objStart);
		if(objEnd == string::npos)
			break;
		string obj = json.substr(objStart, objEnd - objStart + 1);
		CloudSlot &s = slots[i];
		s.slotIndex = static_cast<int>(JsonExtractNumber(obj, "slotIndex"));
		s.unlocked = JsonExtractBool(obj, "unlocked") || (i == 0);
		s.pilotName = JsonExtractString(obj, "pilotName");
		s.flagship = JsonExtractString(obj, "flagship");
		s.system = JsonExtractString(obj, "system");
		s.credits = static_cast<int64_t>(JsonExtractNumber(obj, "credits"));
		s.playTime = JsonExtractNumber(obj, "playTime");
		s.updatedAt = JsonExtractString(obj, "updatedAt");
		s.sizeBytes = static_cast<int64_t>(JsonExtractNumber(obj, "sizeBytes"));
		s.fileName = JsonExtractString(obj, "fileName");
		pos = objEnd + 1;
	}
}



void CloudSyncPanel::RefreshCloudState()
{
#ifdef __EMSCRIPTEN__
	busy = true;
	auto *cb = new function<void(bool, const string &)>([this](bool ok, const string &payload) {
		busy = false;
		if(ok && !payload.empty())
		{
			ParseSlotsJson(payload);
			if(statusMessage.empty())
				statusMessage = "已连接量子黑匣子云端通道。";
		}
		else if(!payload.empty())
			statusMessage = payload;
	});
	EM_ASM({
		var cbPtr = $0;
		var g = (typeof globalThis !== 'undefined') ? globalThis : (typeof window !== 'undefined' ? window : null);
		var mod = (typeof Module !== 'undefined') ? Module : (g ? g.Module : null);
		function done(ok, str) {
			if (mod && mod.ccall) {
				mod.ccall("esOnCloudAsyncResult", null, ["number", "number", "string"], [cbPtr, ok ? 1 : 0, String(str || "")]);
			}
		}
		if (!g || !g.__esCloudBridge) {
			done(false, "云端桥接层未初始化");
			return;
		}
		g.__esCloudBridge.listSlots().then(function(res) {
			done(Boolean(res && res.ok), JSON.stringify(res || {}));
		}).catch(function(err) {
			done(false, String(err || "获取云槽位失败"));
		});
	}, cb);
#else
	statusMessage = "当前原生桌面环境未启用小游戏/Web 云同步桥接。";
#endif
}



void CloudSyncPanel::PromptAuth(const string &mode)
{
	pendingAuthMode = mode;
	pendingAuthUser.clear();
	string title = (mode == "register") ? "注册跨端账号（步骤 1/2）：请输入用户名"
		: (mode == "bind") ? "绑定跨端账密（步骤 1/2）：请输入用户名"
		: "登录跨端账号（步骤 1/2）：请输入用户名";
	GetUI().Push(DialogPanel::RequestString(this, &CloudSyncPanel::OnAuthUsername, title));
}



void CloudSyncPanel::OnAuthUsername(const string &username)
{
	if(username.empty())
		return;
	pendingAuthUser = username;
	string pwdTitle = "请输入「" + username + "」的密码（步骤 2/2）：";
	GetUI().Push(DialogPanel::RequestString(this, &CloudSyncPanel::OnAuthPassword, pwdTitle));
}



void CloudSyncPanel::OnAuthPassword(const string &password)
{
	if(pendingAuthUser.empty() || password.empty())
		return;
	SubmitAuth(pendingAuthMode, pendingAuthUser, password);
}



void CloudSyncPanel::SubmitAuth(const string &mode, const string &username, const string &password)
{
#ifdef __EMSCRIPTEN__
	busy = true;
	statusMessage = "正在通过加密信道核验身份…";
	string reqJson = string("{\"mode\":\"") + EscapeJson(mode)
		+ "\",\"username\":\"" + EscapeJson(username)
		+ "\",\"password\":\"" + EscapeJson(password) + "\"}";
	auto *cb = new function<void(bool, const string &)>([this](bool ok, const string &payload) {
		busy = false;
		if(ok)
		{
			string msg = JsonExtractString(payload, "message");
			statusMessage = msg.empty() ? "身份认证成功。" : msg;
			RefreshCloudState();
		}
		else
		{
			string msg = JsonExtractString(payload, "message");
			statusMessage = msg.empty() ? payload : msg;
		}
	});
	EM_ASM({
		var cbPtr = $0;
		var reqStr = UTF8ToString($1);
		var g = (typeof globalThis !== 'undefined') ? globalThis : (typeof window !== 'undefined' ? window : null);
		var mod = (typeof Module !== 'undefined') ? Module : (g ? g.Module : null);
		function done(ok, str) {
			if (mod && mod.ccall) {
				mod.ccall("esOnCloudAsyncResult", null, ["number", "number", "string"], [cbPtr, ok ? 1 : 0, String(str || "")]);
			}
		}
		if (!g || !g.__esCloudBridge) {
			done(false, "云端桥接层不可用");
			return;
		}
		var req = JSON.parse(reqStr);
		g.__esCloudBridge.registerOrLogin(req.mode, req.username, req.password).then(function(res) {
			done(Boolean(res && res.ok), JSON.stringify(res || {}));
		}).catch(function(err) {
			done(false, String(err || "认证请求异常"));
		});
	}, cb, reqJson.c_str());
#else
	(void)mode;
	(void)username;
	(void)password;
	statusMessage = "当前环境不支持云端认证。";
#endif
}



void CloudSyncPanel::RequestUnlockSlot(int slotIndex)
{
	if(slotIndex < 1 || slotIndex > 2)
		return;
	if(!auth.loggedIn)
	{
		statusMessage = "请先登录或注册跨端账号后再解锁扩展云槽位。";
		return;
	}
	string briefing = "【星穹白金特勤 · 量子黑匣子】\n"
		"观看星网赞助回传后，将为您永久解锁「云槽位 " + to_string(slotIndex + 1)
		+ "」，支持跨端多档安全备份与防误覆盖对比。";
	AegisPlatinum::RequestService(GetUI(), PlatformMonetization::AdSlot::QUANTUM_CLOUD_SYNC,
		briefing, "", [this, slotIndex]() {
#ifdef __EMSCRIPTEN__
			auto *cb = new function<void(bool, const string &)>([this, slotIndex](bool ok, const string &payload) {
				if(ok)
				{
					slots[slotIndex].unlocked = true;
					statusMessage = "已永久解锁云槽位 " + to_string(slotIndex + 1) + "。";
					RefreshCloudState();
				}
				else
					statusMessage = payload;
			});
			EM_ASM({
				var cbPtr = $0;
				var idx = $1;
				var g = (typeof globalThis !== 'undefined') ? globalThis : (typeof window !== 'undefined' ? window : null);
				var mod = (typeof Module !== 'undefined') ? Module : (g ? g.Module : null);
				function done(ok, str) {
					if (mod && mod.ccall) {
						mod.ccall("esOnCloudAsyncResult", null, ["number", "number", "string"], [cbPtr, ok ? 1 : 0, String(str || "")]);
					}
				}
				if (g && g.__esCloudBridge) {
					g.__esCloudBridge.unlockSlot(idx).then(function(res) {
						done(Boolean(res && res.ok), JSON.stringify(res || {}));
					}).catch(function(err) {
						done(false, String(err));
					});
				} else {
					done(false, "云端桥接层不可用");
				}
			}, cb, slotIndex);
#else
			slots[slotIndex].unlocked = true;
			statusMessage = "已解锁云槽位 " + to_string(slotIndex + 1) + "。";
#endif
		});
}



void CloudSyncPanel::HandleUploadClick(int slotIndex)
{
	if(!auth.loggedIn)
	{
		statusMessage = "游客状态禁止上传云端，请先登录或注册跨端账号。";
		return;
	}
	if(!localSummary.exists || localSummary.rawText.empty())
	{
		statusMessage = "当前未检测到可上传的本地存档文件。";
		return;
	}
	const CloudSlot &s = slots[slotIndex];
	if(!s.unlocked && slotIndex != 0)
	{
		RequestUnlockSlot(slotIndex);
		return;
	}
	bool hasCloud = !s.pilotName.empty() || s.sizeBytes > 0;
	bool differs = hasCloud && (s.pilotName != localSummary.pilotName
		|| fabs(s.playTime - localSummary.playTime) > 1.
		|| s.credits != localSummary.credits);
	if(differs)
	{
		conflictOpen = true;
		conflictSlot = slotIndex;
		conflictFromUpload = true;
		return;
	}
	ExecuteUpload(slotIndex);
}



void CloudSyncPanel::HandleDownloadClick(int slotIndex)
{
	if(!auth.loggedIn)
	{
		statusMessage = "游客状态无法拉取云端存档，请先登录。";
		return;
	}
	const CloudSlot &s = slots[slotIndex];
	if(!s.unlocked && slotIndex != 0)
	{
		RequestUnlockSlot(slotIndex);
		return;
	}
	if(s.pilotName.empty() && s.sizeBytes <= 0)
	{
		statusMessage = "该云槽位暂无存档可供拉取。";
		return;
	}
	bool differs = localSummary.exists && (s.pilotName != localSummary.pilotName
		|| fabs(s.playTime - localSummary.playTime) > 1.
		|| s.credits != localSummary.credits);
	if(differs)
	{
		conflictOpen = true;
		conflictSlot = slotIndex;
		conflictFromUpload = false;
		return;
	}
	ExecuteDownload(slotIndex);
}



void CloudSyncPanel::ExecuteUpload(int slotIndex)
{
#ifdef __EMSCRIPTEN__
	conflictOpen = false;
	busy = true;
	statusMessage = "正在压制 .sav.gz 并直传腾讯云 COS…";
	string metaJson = string("{\"pilotName\":\"") + EscapeJson(localSummary.pilotName)
		+ "\",\"flagship\":\"" + EscapeJson(localSummary.flagship)
		+ "\",\"system\":\"" + EscapeJson(localSummary.system)
		+ "\",\"credits\":" + to_string(localSummary.credits)
		+ ",\"playTime\":" + to_string(localSummary.playTime)
		+ ",\"updatedAt\":\"" + EscapeJson(localSummary.updatedAt) + "\"}";
	auto *cb = new function<void(bool, const string &)>([this](bool ok, const string &payload) {
		busy = false;
		string msg = JsonExtractString(payload, "message");
		statusMessage = msg.empty() ? (ok ? "上传成功。" : payload) : msg;
		if(ok)
			RefreshCloudState();
	});
	EM_ASM({
		var cbPtr = $0;
		var idx = $1;
		var fileName = UTF8ToString($2);
		var rawText = UTF8ToString($3);
		var metaStr = UTF8ToString($4);
		var g = (typeof globalThis !== 'undefined') ? globalThis : (typeof window !== 'undefined' ? window : null);
		var mod = (typeof Module !== 'undefined') ? Module : (g ? g.Module : null);
		function done(ok, str) {
			if (mod && mod.ccall) {
				mod.ccall("esOnCloudAsyncResult", null, ["number", "number", "string"], [cbPtr, ok ? 1 : 0, String(str || "")]);
			}
		}
		if (!g || !g.__esCloudBridge) {
			done(false, "云端桥接层不可用");
			return;
		}
		g.__esCloudBridge.uploadSlot(idx, fileName, rawText, JSON.parse(metaStr)).then(function(res) {
			done(Boolean(res && res.ok), JSON.stringify(res || {}));
		}).catch(function(err) {
			done(false, String(err || "上传失败"));
		});
	}, cb, slotIndex, localSummary.fileName.c_str(), localSummary.rawText.c_str(), metaJson.c_str());
#else
	(void)slotIndex;
	conflictOpen = false;
	statusMessage = "当前环境不支持云端上传。";
#endif
}



void CloudSyncPanel::ExecuteDownload(int slotIndex)
{
#ifdef __EMSCRIPTEN__
	conflictOpen = false;
	busy = true;
	statusMessage = "正在通过 COS 预签名链接拉取并解压 .sav.gz…";
	auto *cb = new function<void(bool, const string &)>([this](bool ok, const string &payload) {
		busy = false;
		if(!ok)
		{
			string msg = JsonExtractString(payload, "message");
			statusMessage = msg.empty() ? payload : msg;
			return;
		}
		string fileName = JsonExtractString(payload, "fileName");
		string text = JsonExtractString(payload, "text");
		if(fileName.empty())
			fileName = "cloud_restored.txt";
		if(text.empty())
		{
			statusMessage = "云端存档内容为空，已取消覆盖本地。";
			return;
		}
		Files::Write(Files::Saves() / fileName, text);
		Files::SyncSaves();
		RefreshLocalSummary();
		if(onCloudRestored)
			onCloudRestored();
		string msg = JsonExtractString(payload, "message");
		statusMessage = (msg.empty() ? "云端拉取成功" : msg) + "（已写入本地：" + fileName + "）";
	});
	EM_ASM({
		var cbPtr = $0;
		var idx = $1;
		var g = (typeof globalThis !== 'undefined') ? globalThis : (typeof window !== 'undefined' ? window : null);
		var mod = (typeof Module !== 'undefined') ? Module : (g ? g.Module : null);
		function done(ok, str) {
			if (mod && mod.ccall) {
				mod.ccall("esOnCloudAsyncResult", null, ["number", "number", "string"], [cbPtr, ok ? 1 : 0, String(str || "")]);
			}
		}
		if (!g || !g.__esCloudBridge) {
			done(false, "云端桥接层不可用");
			return;
		}
		g.__esCloudBridge.downloadSlot(idx).then(function(res) {
			done(Boolean(res && res.ok), JSON.stringify(res || {}));
		}).catch(function(err) {
			done(false, String(err || "拉取失败"));
		});
	}, cb, slotIndex);
#else
	(void)slotIndex;
	conflictOpen = false;
	statusMessage = "当前环境不支持云端拉取。";
#endif
}



void CloudSyncPanel::Draw()
{
	DrawBackdrop();
	zones.clear();

	const Font &titleFont = FontSet::Get(18);
	const Font &font = FontSet::Get(14);
	const Color &bright = *GameData::Colors().Get("bright");
	const Color &dim = *GameData::Colors().Get("medium");
	const Color bg(0.05f, 0.08f, 0.13f, 0.97f);
	const Color cardBg(0.08f, 0.12f, 0.19f, 0.96f);
	const Color cardSelBg(0.12f, 0.20f, 0.30f, 0.98f);
	const Color border(0.28f, 0.45f, 0.62f, 0.95f);
	const Color btnBg(0.13f, 0.20f, 0.30f, 0.96f);
	const Color btnAccent(0.18f, 0.40f, 0.62f, 0.98f);
	const Color btnDisabled(0.10f, 0.12f, 0.16f, 0.85f);
	const Color warnColor(0.95f, 0.72f, 0.25f, 1.f);

	double panelW = min(980., Screen::Width() - 40.);
	double panelH = min(560., Screen::Height() - 40.);
	Point center(0., 0.);
	Rectangle frame(center, Point(panelW, panelH));
	FillShader::Fill(frame, bg);
	FillShader::Fill(Point(0., frame.Top()), Point(panelW, 1.5), border);
	FillShader::Fill(Point(0., frame.Bottom()), Point(panelW, 1.5), border);
	FillShader::Fill(Point(frame.Left(), 0.), Point(1.5, panelH), border);
	FillShader::Fill(Point(frame.Right(), 0.), Point(1.5, panelH), border);

	auto drawBtn = [&](const string &label, double cx, double cy, double w, double h,
		int action, int slotIdx, bool accent, bool enabled = true) {
		Rectangle r(Point(cx, cy), Point(w, h));
		FillShader::Fill(r, !enabled ? btnDisabled : (accent ? btnAccent : btnBg));
		FillShader::Fill(Point(cx, r.Top()), Point(w, 1.), border);
		FillShader::Fill(Point(cx, r.Bottom()), Point(w, 1.), border);
		font.Draw({label, {static_cast<int>(w - 8.), Alignment::CENTER}},
			Point(r.Left() + 4., cy - 8.), enabled ? bright : dim);
		if(enabled)
			zones.push_back({r, action, slotIdx});
	};

	// Title bar.
	titleFont.Draw("量子黑匣子 · 跨端云存档（腾讯云 COS）",
		Point(frame.Left() + 20., frame.Top() + 14.), bright);
	font.Draw("60秒预签名直传 · .sav.gz <= 1 MB · 防误覆盖校验",
		Point(frame.Right() - 320., frame.Top() + 18.), dim);

	// Zone 1: Identity / Auth bar.
	Rectangle authBar(Point(0., frame.Top() + 74.), Point(panelW - 40., 56.));
	FillShader::Fill(authBar, cardBg);
	FillShader::Fill(Point(0., authBar.Top()), Point(authBar.Width(), 1.), border);
	FillShader::Fill(Point(0., authBar.Bottom()), Point(authBar.Width(), 1.), border);

	string identityText;
	if(auth.loggedIn)
	{
		if(auth.provider == "wechat")
			identityText = "当前身份：微信静默已登录" + (auth.hasBoundAccount ? ("（已绑定账号：" + auth.username + "）") : "（建议绑定跨端账密）");
		else if(auth.provider == "douyin")
			identityText = "当前身份：抖音静默已登录" + (auth.hasBoundAccount ? ("（已绑定账号：" + auth.username + "）") : "（建议绑定跨端账密）");
		else
			identityText = "当前身份：跨端账号已登录 · " + auth.username;
	}
	else
		identityText = "当前身份：网页游客（受限 · 禁止上传云端，请先登录或注册）";

	font.Draw({identityText, {500, Alignment::LEFT, Truncate::BACK}},
		Point(authBar.Left() + 16., authBar.Center().Y() - 8.), auth.loggedIn ? bright : warnColor);

	double authRight = authBar.Right() - 12.;
	drawBtn("绑定跨端账密", authRight - 58., authBar.Center().Y(), 116., 32., 12, -1, false, true);
	drawBtn("注册账号", authRight - 58. - 124., authBar.Center().Y(), 96., 32., 11, -1, false, true);
	drawBtn("登录账号", authRight - 58. - 228., authBar.Center().Y(), 96., 32., 10, -1, !auth.loggedIn, true);

	// Zone 2: 3 Quantum Black Box cloud slot cards.
	double cardsTop = authBar.Bottom() + 18.;
	double cardGap = 16.;
	double cardW = (panelW - 40. - cardGap * 2.) / 3.;
	double cardH = 290.;
	double cardsLeft = frame.Left() + 20.;

	for(int i = 0; i < 3; ++i)
	{
		const CloudSlot &s = slots[i];
		double cx = cardsLeft + i * (cardW + cardGap) + cardW * 0.5;
		double cy = cardsTop + cardH * 0.5;
		Rectangle card(Point(cx, cy), Point(cardW, cardH));
		bool sel = (i == selectedSlot);
		FillShader::Fill(card, sel ? cardSelBg : cardBg);
		FillShader::Fill(Point(cx, card.Top()), Point(cardW, sel ? 2. : 1.), border);
		FillShader::Fill(Point(cx, card.Bottom()), Point(cardW, sel ? 2. : 1.), border);
		zones.push_back({card, 1, i});

		string header = (i == 0) ? "槽位 1 [免费]" : ("槽位 " + to_string(i + 1) + " [白金扩展]");
		font.Draw(header, Point(card.Left() + 14., card.Top() + 14.), bright);
		string badge = (s.unlocked || i == 0) ? "已解锁" : "未解锁";
		font.Draw({badge, {80, Alignment::RIGHT}}, Point(card.Right() - 94., card.Top() + 14.),
			(s.unlocked || i == 0) ? Color(0.35f, 0.85f, 0.55f, 1.f) : warnColor);

		double ty = card.Top() + 50.;
		auto line = [&](const string &label, const string &val) {
			font.Draw(label, Point(card.Left() + 14., ty), dim);
			font.Draw({val, {static_cast<int>(cardW - 100.), Alignment::RIGHT, Truncate::BACK}},
				Point(card.Left() + 86., ty), bright);
			ty += 24.;
		};

		if(!s.unlocked && i != 0)
		{
			font.Draw("该云槽位尚未开启", Point(card.Left() + 14., card.Center().Y() - 28.), warnColor);
			font.Draw("白金特勤可永久解锁", Point(card.Left() + 14., card.Center().Y() - 6.), dim);
			drawBtn("白金解锁", cx, card.Bottom() - 36., cardW - 28., 34., 2, i, true, auth.loggedIn && !busy);
		}
		else if(s.pilotName.empty() && s.sizeBytes <= 0)
		{
			font.Draw("（空槽位，暂无云端存档）", Point(card.Left() + 14., card.Center().Y() - 20.), dim);
			drawBtn("上传当前存档", cx, card.Bottom() - 78., cardW - 28., 32., 3, i, true, auth.loggedIn && localSummary.exists && !busy);
			drawBtn("拉取至本地", cx, card.Bottom() - 36., cardW - 28., 32., 4, i, false, false);
		}
		else
		{
			line("驾驶员", s.pilotName);
			line("旗舰", s.flagship.empty() ? "-" : s.flagship);
			line("星系", s.system.empty() ? "-" : s.system);
			line("信用点", Format::CreditString(s.credits, false));
			line("航行时长", Format::PlayTime(s.playTime));
			line("更新时间", s.updatedAt.empty() ? "-" : s.updatedAt);
			line("压包大小", FormatBytes(s.sizeBytes));
			drawBtn("上传当前存档", cx, card.Bottom() - 78., cardW - 28., 32., 3, i, true, auth.loggedIn && localSummary.exists && !busy);
			drawBtn("拉取至本地", cx, card.Bottom() - 36., cardW - 28., 32., 4, i, false, auth.loggedIn && !busy);
		}
	}

	// Zone 3: Local save info & status footer.
	double footerTop = cardsTop + cardH + 16.;
	string localInfo = localSummary.exists
		? ("本地当前存档：" + localSummary.pilotName + " | " + (localSummary.flagship.empty() ? "-" : localSummary.flagship)
			+ " | " + (localSummary.system.empty() ? "-" : localSummary.system)
			+ " | " + Format::CreditString(localSummary.credits, false)
			+ " | " + Format::PlayTime(localSummary.playTime))
		: "本地当前存档：暂无已选中档案";
	font.Draw({localInfo, {static_cast<int>(panelW - 240.), Alignment::LEFT, Truncate::BACK}},
		Point(frame.Left() + 20., footerTop), dim);
	if(!statusMessage.empty())
		font.Draw({statusMessage, {static_cast<int>(panelW - 240.), Alignment::LEFT, Truncate::BACK}},
			Point(frame.Left() + 20., footerTop + 26.), bright);

	drawBtn("刷新", frame.Right() - 196., frame.Bottom() - 32., 88., 34., 5, -1, false, !busy);
	drawBtn("返回", frame.Right() - 96., frame.Bottom() - 32., 88., 34., 6, -1, false, true);

	// Conflict comparison modal overlay (prevents silent overwrite).
	if(conflictOpen && conflictSlot >= 0 && conflictSlot < 3)
	{
		zones.clear();
		FillShader::Fill(frame, Color(0.f, 0.f, 0.f, 0.65f));
		double mw = 680.;
		double mh = 320.;
		Rectangle modal(center, Point(mw, mh));
		FillShader::Fill(modal, Color(0.07f, 0.10f, 0.16f, 0.99f));
		FillShader::Fill(Point(0., modal.Top()), Point(mw, 2.), warnColor);
		FillShader::Fill(Point(0., modal.Bottom()), Point(mw, 2.), warnColor);

		titleFont.Draw("存档冲突对比 · 请确认覆盖方向",
			Point(modal.Left() + 22., modal.Top() + 18.), warnColor);

		const CloudSlot &cs = slots[conflictSlot];
		auto drawCol = [&](double leftX, const string &heading, const string &pilot, const string &ship,
			const string &sys, int64_t creds, double ptime, const string &upd) {
			Rectangle col(Point(leftX + 150., modal.Center().Y() - 6.), Point(300., 185.));
			FillShader::Fill(col, cardBg);
			font.Draw(heading, Point(col.Left() + 12., col.Top() + 10.), bright);
			double y = col.Top() + 40.;
			auto row = [&](const string &k, const string &v) {
				font.Draw(k, Point(col.Left() + 12., y), dim);
				font.Draw({v, {195, Alignment::RIGHT, Truncate::BACK}}, Point(col.Left() + 90., y), bright);
				y += 24.;
			};
			row("驾驶员", pilot.empty() ? "-" : pilot);
			row("旗舰", ship.empty() ? "-" : ship);
			row("星系", sys.empty() ? "-" : sys);
			row("信用点", Format::CreditString(creds, false));
			row("航行时长", Format::PlayTime(ptime));
			row("更新时间", upd.empty() ? "-" : upd);
		};

		drawCol(modal.Left() + 24., "本地存档", localSummary.pilotName, localSummary.flagship,
			localSummary.system, localSummary.credits, localSummary.playTime, localSummary.updatedAt);
		drawCol(modal.Right() - 324., "云端存档（槽位 " + to_string(conflictSlot + 1) + "）", cs.pilotName,
			cs.flagship, cs.system, cs.credits, cs.playTime, cs.updatedAt);

		drawBtn("覆盖云端", -160., modal.Bottom() - 34., 150., 34., 20, conflictSlot, conflictFromUpload, true);
		drawBtn("以云端覆盖本地", 20., modal.Bottom() - 34., 170., 34., 21, conflictSlot, !conflictFromUpload, true);
		drawBtn("取消", 200., modal.Bottom() - 34., 120., 34., 22, -1, false, true);
	}
}



bool CloudSyncPanel::KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress)
{
	if(key == SDLK_ESCAPE)
	{
		if(conflictOpen)
			conflictOpen = false;
		else
			GetUI().Pop(this);
		return true;
	}
	return false;
}



bool CloudSyncPanel::Click(int x, int y, MouseButton button, int clicks)
{
	if(button != MouseButton::LEFT)
		return false;

	Point p(x, y);
	// Check from back to front so buttons inside cards win over card background.
	for(auto it = zones.rbegin(); it != zones.rend(); ++it)
	{
		if(!it->rect.Contains(p))
			continue;
		switch(it->action)
		{
		case 1:
			selectedSlot = it->slotIndex;
			break;
		case 2:
			RequestUnlockSlot(it->slotIndex);
			break;
		case 3:
			HandleUploadClick(it->slotIndex);
			break;
		case 4:
			HandleDownloadClick(it->slotIndex);
			break;
		case 5:
			RefreshLocalSummary();
			RefreshCloudState();
			break;
		case 6:
			GetUI().Pop(this);
			break;
		case 10:
			PromptAuth("login");
			break;
		case 11:
			PromptAuth("register");
			break;
		case 12:
			PromptAuth("bind");
			break;
		case 20:
			ExecuteUpload(it->slotIndex);
			break;
		case 21:
			ExecuteDownload(it->slotIndex);
			break;
		case 22:
			conflictOpen = false;
			break;
		default:
			break;
		}
		return true;
	}
	return true;
}

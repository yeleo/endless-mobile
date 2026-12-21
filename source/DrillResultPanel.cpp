/* DrillResultPanel.cpp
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

#include "DrillResultPanel.h"

#include "Color.h"
#include "GameData.h"
#include "LiveryPanel.h"
#include "PlayerInfo.h"
#include "Point.h"
#include "Screen.h"
#include "StartConditionsPanel.h"
#include "TacticalDrill.h"
#include "UI.h"
#include "UiRectShader.h"
#include "image/Sprite.h"
#include "image/SpriteSet.h"
#include "shader/SpriteShader.h"
#include "text/Alignment.h"
#include "text/DisplayLabel.h"
#include "text/DisplayText.h"
#include "text/Font.h"
#include "text/FontSet.h"
#include "text/Truncate.h"

#ifdef __EMSCRIPTEN__
#include <emscripten.h>
#endif

#include <algorithm>
#include <cstdio>
#include <string>

using namespace std;

namespace {
	string g_posterStatusMessage;
	bool g_hasPosterStatus = false;

	string JsonEscape(const string &s)
	{
		string out;
		out.reserve(s.size() + 4);
		for(unsigned char c : s)
		{
			if(c == '"' || c == '\\')
			{
				out.push_back('\\');
				out.push_back(static_cast<char>(c));
			}
			else if(c == '\n')
				out += "\\n";
			else if(c == '\r')
				out += "\\r";
			else if(c == '\t')
				out += "\\t";
			else if(c < 0x20)
				out.push_back(' ');
			else
				out.push_back(static_cast<char>(c));
		}
		return out;
	}

	string BuildPosterMetaJson(const DrillResult &res, const PlayerInfo &realPlayer)
	{
		string captain = res.payload.captainName;
		if(realPlayer.IsLoaded())
			captain = CjkDisplay::FormatPilotName(realPlayer.FirstName(), realPlayer.LastName());
		if(captain.empty())
			captain = "星际舰长";
		const string shipLabel = CjkDisplay::ObjectLabel("ship", res.payload.shipName);
		const string swizzleLabel = LiveryPanel::SwizzleDisplayName(res.payload.swizzle);
		const string timeStr = ShareCodec::FormatTenths(res.elapsedTenths);

		string deltaStr;
		if(res.victory && res.targetTimeTenths > 0)
		{
			char buf[64];
			if(res.elapsedTenths < res.targetTimeTenths)
				snprintf(buf, sizeof(buf), "刷新纪录 -%.1f 秒（目标 %s）",
					(res.targetTimeTenths - res.elapsedTenths) / 10.0,
					ShareCodec::FormatTenths(res.targetTimeTenths).c_str());
			else
				snprintf(buf, sizeof(buf), "距目标纪录 +%.1f 秒（目标 %s）",
					(res.elapsedTenths - res.targetTimeTenths) / 10.0,
					ShareCodec::FormatTenths(res.targetTimeTenths).c_str());
			deltaStr = buf;
		}
		else if(res.victory)
			deltaStr = "首战清剿纪录已归档";
		else
			deltaStr = "模拟演习不损耗真实舰体与星际账户";

		string json = "{";
		json += "\"captainName\":\"" + JsonEscape(captain) + "\",";
		json += "\"shipName\":\"" + JsonEscape(shipLabel) + "\",";
		json += "\"swizzle\":" + to_string(max(0, min(28, res.payload.swizzle))) + ",";
		json += "\"swizzleName\":\"" + JsonEscape(swizzleLabel) + "\",";
		json += "\"timeText\":\"" + JsonEscape(timeStr) + "\",";
		json += "\"defeated\":" + to_string(res.defeated) + ",";
		json += "\"total\":" + to_string(res.total) + ",";
		json += "\"victory\":" + string(res.victory ? "true" : "false") + ",";
		json += "\"deltaText\":\"" + JsonEscape(deltaStr) + "\"";
		json += "}";
		return json;
	}
}



#ifdef __EMSCRIPTEN__
extern "C" {
EMSCRIPTEN_KEEPALIVE void esOnDrillPosterStatus(int ok, const char *msg)
{
	(void)ok;
	g_posterStatusMessage = (msg && msg[0]) ? string(msg) : "";
	g_hasPosterStatus = !g_posterStatusMessage.empty();
}
}
#endif



DrillResultPanel::DrillResultPanel(PlayerInfo &realPlayer, UI &gamePanels, DrillResult result)
	: realPlayer(realPlayer), gamePanels(gamePanels), result(std::move(result))
{
}



void DrillResultPanel::Step()
{
	if(g_hasPosterStatus)
	{
		statusText = std::move(g_posterStatusMessage);
		g_posterStatusMessage.clear();
		g_hasPosterStatus = false;
	}
}



void DrillResultPanel::Draw()
{
	DrawBackdrop();
	ClearZones();

	const Font &titleFont = FontSet::Get(18);
	const Font &font = FontSet::Get(14);
	const Color &bright = *GameData::Colors().Get("bright");
	const Color &medium = *GameData::Colors().Get("medium");
	const Color &dim = *GameData::Colors().Get("dim");
	const Color &bg = *GameData::Colors().Get("panel background");
	const Color btnBase(0.08f, 0.08f, 0.08f, 1.f);
	const Color btnAccent(0.14f, 0.14f, 0.14f, 1.f);

	const double safeLeft = Screen::SafeLeft();
	const double safeRight = Screen::SafeRight();
	const double safeTop = max(Screen::SafeTop(), Screen::CapsuleAvoidTop());
	const double safeBottom = Screen::SafeBottom();
	const double availW = max(320., Screen::Width() - safeLeft - safeRight - 32.);
	const double availH = max(220., Screen::Height() - safeTop - safeBottom - 24.);
	const double panelW = min(600., availW);
	const double panelH = min(300., availH);

	const Point center(
		Screen::Left() + safeLeft + 16. + availW * 0.5,
		Screen::Top() + safeTop + 12. + availH * 0.5);
	const Rectangle frame(center, Point(panelW, panelH));

	UiRectShader::Fill(center, Point(panelW, panelH), bg);

	// Title.
	const string heading = result.victory ? "战术演习 · 清剿完成" : "战术演习 · 结算";
	titleFont.Draw({heading, {static_cast<int>(panelW - 40.), Alignment::CENTER}},
		Point(frame.Left() + 20., frame.Top() + 24.), bright);

	// Summary stats.
	const string shipLabel = CjkDisplay::ObjectLabel("ship", result.payload.shipName);
	const string swizzleLabel = LiveryPanel::SwizzleDisplayName(result.payload.swizzle);
	double y = frame.Top() + 68.;
	font.Draw({"演习旗舰：「" + shipLabel + "」  涂装：「" + swizzleLabel + "」",
		{static_cast<int>(panelW - 48.), Alignment::CENTER, Truncate::MIDDLE}},
		Point(frame.Left() + 24., y), medium);
	y += 28.;

	string timeStr = ShareCodec::FormatTenths(result.elapsedTenths);
	string statLine = "清剿敌舰：" + to_string(result.defeated) + " / " + to_string(result.total)
		+ "    本次用时：" + timeStr;
	font.Draw({statLine, {static_cast<int>(panelW - 48.), Alignment::CENTER}},
		Point(frame.Left() + 24., y), bright);
	y += 28.;

	string recordLine;
	if(result.victory && result.targetTimeTenths > 0)
	{
		if(result.elapsedTenths < result.targetTimeTenths)
		{
			char buf[64];
			snprintf(buf, sizeof(buf), "刷新纪录 -%.1f 秒（目标 %s）",
				(result.targetTimeTenths - result.elapsedTenths) / 10.0,
				ShareCodec::FormatTenths(result.targetTimeTenths).c_str());
			recordLine = buf;
		}
		else
		{
			char buf[64];
			snprintf(buf, sizeof(buf), "距目标纪录 +%.1f 秒（目标 %s）",
				(result.elapsedTenths - result.targetTimeTenths) / 10.0,
				ShareCodec::FormatTenths(result.targetTimeTenths).c_str());
			recordLine = buf;
		}
	}
	else if(result.victory)
		recordLine = "首战清剿纪录已归档，可向同僚发送同波次试驾邀约";
	else
		recordLine = "模拟演习不损耗真实舰体与星际账户";

	font.Draw({recordLine, {static_cast<int>(panelW - 48.), Alignment::CENTER, Truncate::MIDDLE}},
		Point(frame.Left() + 24., y), dim);

	if(!statusText.empty())
		font.Draw({statusText, {static_cast<int>(panelW - 48.), Alignment::CENTER, Truncate::MIDDLE}},
			Point(frame.Left() + 24., frame.Bottom() - 86.), bright);

	// 4 native ui/wide button actions (no double white lines).
	const Sprite *wideBtn = SpriteSet::Get("ui/wide button");
	const double btnY = frame.Bottom() - 34.;
	const double btnH = 32.;
	const double gap = 10.;
	const double btnW = min(132., (panelW - 40. - gap * 3.) / 4.);
	const double totalW = btnW * 4. + gap * 3.;
	const double leftX = center.X() - totalW * 0.5;

	auto drawBtn = [&](const string &label, double cx, bool accent, function<void()> onClick) {
		Rectangle r(Point(cx, btnY), Point(btnW, btnH));
		if(wideBtn && wideBtn->IsLoaded() && wideBtn->Width() > 20.f && wideBtn->Height() > 20.f)
		{
			float innerW = max(1.f, wideBtn->Width() - 20.f);
			float innerH = max(1.f, wideBtn->Height() - 20.f);
			float zoom = min(static_cast<float>(btnW) / innerW, static_cast<float>(btnH) / innerH);
			SpriteShader::Draw(wideBtn, Point(cx, btnY), zoom);
		}
		else
			UiRectShader::Fill(Point(cx, btnY), Point(btnW, btnH), accent ? btnAccent : btnBase);

		font.Draw({label, {static_cast<int>(btnW - 8.), Alignment::CENTER}},
			Point(r.Left() + 4., btnY - 8.), accent ? bright : medium);
		AddZone(r, std::move(onClick));
	};

	const string exitLabel = (!realPlayer.IsLoaded() || result.fromInvite) ? "正式启航" : "返回星港";
	drawBtn("邀友试驾", leftX + btnW * 0.5, true, [this]() { OnShare(); });
	drawBtn("保存战报", leftX + btnW * 1.5 + gap, false, [this]() { OnSavePoster(); });
	drawBtn("再次演习", leftX + btnW * 2.5 + gap * 2., false, [this]() { OnRetry(); });
	drawBtn(exitLabel, leftX + btnW * 3.5 + gap * 3., false, [this]() { OnExit(); });
}



bool DrillResultPanel::KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress)
{
	if(key == SDLK_ESCAPE || key == SDLK_AC_BACK)
	{
		OnExit();
		return true;
	}
	return false;
}



bool DrillResultPanel::Click(int x, int y, MouseButton button, int clicks)
{
	return true;
}



void DrillResultPanel::OnShare()
{
	SharePayload out = result.payload;
	out.mode = result.victory ? "speedrun" : "trial";
	out.timeTenths = result.victory ? result.elapsedTenths : 0;
	if(realPlayer.IsLoaded())
		out.captainName = CjkDisplay::FormatPilotName(realPlayer.FirstName(), realPlayer.LastName());
	if(out.giftId.empty())
		out.giftId = ShareCodec::GenerateGiftId(out.seed);

	// Strictly NO reward granted to the sharer.
#ifdef __EMSCRIPTEN__
	const string token = ShareCodec::Encode(out);
	const string query = "invite=" + token;
	const string title = ShareCodec::BuildShareTitle(out);
	const string metaJson = BuildPosterMetaJson(result, realPlayer);
	EM_ASM({
		var t = UTF8ToString($0);
		var q = UTF8ToString($1);
		var mStr = UTF8ToString($2);
		var g = typeof globalThis !== 'undefined' ? globalThis : window;
		var meta = {};
		try { meta = JSON.parse(mStr); } catch (_) {}
		var imgUrl = "";
		try {
			if (g && g.__esMinigameBridge && typeof g.__esMinigameBridge.renderDrillPoster === 'function') {
				var rendered = g.__esMinigameBridge.renderDrillPoster(meta);
				if (rendered && typeof rendered === 'string') imgUrl = rendered;
			}
		} catch (_) {}
		if (g && typeof g.__esShareChallenge === 'function') {
			g.__esShareChallenge(t, q, imgUrl);
		}
	}, title.c_str(), query.c_str(), metaJson.c_str());
#else
	ShareCodec::ShareChallenge(out);
#endif
	statusText = "试驾邀约已生成（受邀新舰长首航停港可领 25,000 信用点启动补给）";
}



void DrillResultPanel::OnSavePoster()
{
#ifdef __EMSCRIPTEN__
	const string metaJson = BuildPosterMetaJson(result, realPlayer);
	statusText = "正在生成星舰战报海报…";
	EM_ASM({
		var mStr = UTF8ToString($0);
		var g = typeof globalThis !== 'undefined' ? globalThis : window;
		var meta = {};
		try { meta = JSON.parse(mStr); } catch (_) {}
		var report = function(ok, msg) {
			if (g && g.Module && typeof g.Module.ccall === 'function' && typeof g.Module._esOnDrillPosterStatus === 'function') {
				try { g.Module.ccall('esOnDrillPosterStatus', null, ['number', 'string'], [ok ? 1 : 0, msg]); } catch (_) {}
			}
		};
		if (g && g.__esMinigameBridge && typeof g.__esMinigameBridge.saveDrillPoster === 'function') {
			g.__esMinigameBridge.saveDrillPoster(meta, function(ok, msg) {
				report(ok, msg || (ok ? '战报海报已保存' : '战报海报导出失败'));
			});
		} else {
			report(false, '当前环境暂不支持导出海报');
		}
	}, metaJson.c_str());
#else
	statusText = "当前平台暂不支持导出海报图片";
#endif
}



void DrillResultPanel::OnRetry()
{
	SharePayload retry = result.payload;
	bool fromInvite = result.fromInvite;
	GetUI().Pop(this);
	GetUI().Push(new TacticalDrillPanel(realPlayer, gamePanels, retry, nullptr, fromInvite));
}



void DrillResultPanel::OnExit()
{
	bool launchNewPilot = (!realPlayer.IsLoaded() && result.fromInvite);
	string giftId = result.payload.giftId;
	GetUI().Pop(this);
	if(launchNewPilot)
	{
		if(!giftId.empty())
			ShareCodec::SetPendingGiftClaim(giftId);
		GetUI().Push(new StartConditionsPanel(realPlayer, gamePanels, GameData::StartOptions(), nullptr));
	}
}

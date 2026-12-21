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
#include "PlayerInfo.h"
#include "Point.h"
#include "Screen.h"
#include "StartConditionsPanel.h"
#include "TacticalDrill.h"
#include "UI.h"
#include "image/Sprite.h"
#include "image/SpriteSet.h"
#include "shader/FillShader.h"
#include "shader/SpriteShader.h"
#include "text/Alignment.h"
#include "text/DisplayLabel.h"
#include "text/DisplayText.h"
#include "text/Font.h"
#include "text/FontSet.h"
#include "text/Truncate.h"

#include <algorithm>
#include <cstdio>

using namespace std;



DrillResultPanel::DrillResultPanel(PlayerInfo &realPlayer, UI &gamePanels, DrillResult result)
	: realPlayer(realPlayer), gamePanels(gamePanels), result(std::move(result))
{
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
	const Color &border = *GameData::Colors().Get("panel outline");
	const Color &hairline = *GameData::Colors().Get("logbook line");
	const Color activeOutline(0.75f, 0.75f, 0.75f, 1.f);
	const Color btnBase(0.08f, 0.08f, 0.08f, 1.f);
	const Color btnAccent(0.14f, 0.14f, 0.14f, 1.f);

	const double safeLeft = Screen::SafeLeft();
	const double safeRight = Screen::SafeRight();
	const double safeTop = max(Screen::SafeTop(), Screen::CapsuleAvoidTop());
	const double safeBottom = Screen::SafeBottom();
	const double availW = max(320., Screen::Width() - safeLeft - safeRight - 32.);
	const double availH = max(220., Screen::Height() - safeTop - safeBottom - 24.);
	const double panelW = min(560., availW);
	const double panelH = min(310., availH);

	const Point center(
		Screen::Left() + safeLeft + 16. + availW * 0.5,
		Screen::Top() + safeTop + 12. + availH * 0.5);
	const Rectangle frame(center, Point(panelW, panelH));

	FillShader::Fill(frame, bg);
	FillShader::Fill(Point(center.X(), frame.Top()), Point(panelW, 1.), border);
	FillShader::Fill(Point(center.X(), frame.Bottom()), Point(panelW, 1.), border);
	FillShader::Fill(Point(frame.Left(), center.Y()), Point(1., panelH), border);
	FillShader::Fill(Point(frame.Right(), center.Y()), Point(1., panelH), border);

	// Title.
	const string heading = result.victory ? "战术演习 · 清剿完成" : "战术演习 · 结算";
	titleFont.Draw({heading, {static_cast<int>(panelW - 40.), Alignment::CENTER}},
		Point(frame.Left() + 20., frame.Top() + 20.), bright);
	FillShader::Fill(Point(center.X(), frame.Top() + 50.), Point(panelW - 40., 1.), hairline);

	// Summary stats.
	const string shipLabel = CjkDisplay::ObjectLabel("ship", result.payload.shipName);
	double y = frame.Top() + 68.;
	font.Draw({"演习旗舰：「" + shipLabel + "」  涂装 #" + to_string(result.payload.swizzle),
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
		recordLine = "首战清剿纪录已锁定，可发起同波次挑衅";
	else
		recordLine = "随时可再次演习，演习过程不影响正式存档";

	font.Draw({recordLine, {static_cast<int>(panelW - 48.), Alignment::CENTER, Truncate::MIDDLE}},
		Point(frame.Left() + 24., y), dim);

	if(!statusText.empty())
		font.Draw({statusText, {static_cast<int>(panelW - 48.), Alignment::CENTER, Truncate::MIDDLE}},
			Point(frame.Left() + 24., frame.Bottom() - 88.), bright);

	// 3 native ui/wide button actions.
	FillShader::Fill(Point(center.X(), frame.Bottom() - 62.), Point(panelW - 40., 1.), hairline);
	const Sprite *wideBtn = SpriteSet::Get("ui/wide button");
	const double btnY = frame.Bottom() - 32.;
	const double btnH = 34.;
	const double gap = 12.;
	const double btnW = min(160., (panelW - 40. - gap * 2.) / 3.);
	const double startX = center.X() - btnW - gap;

	auto drawBtn = [&](const string &label, double cx, bool accent, function<void()> onClick) {
		Rectangle r(Point(cx, btnY), Point(btnW, btnH));
		if(wideBtn && wideBtn->IsLoaded() && wideBtn->Width() > 20.f && wideBtn->Height() > 20.f)
		{
			float innerW = max(1.f, wideBtn->Width() - 20.f);
			float innerH = max(1.f, wideBtn->Height() - 20.f);
			float zoom = min(static_cast<float>(btnW) / innerW, static_cast<float>(btnH) / innerH);
			SpriteShader::Draw(wideBtn, Point(cx, btnY), zoom);
			if(accent)
			{
				FillShader::Fill(Point(cx, r.Top()), Point(btnW, 1.), activeOutline);
				FillShader::Fill(Point(cx, r.Bottom()), Point(btnW, 1.), activeOutline);
			}
		}
		else
		{
			const Color &edge = accent ? activeOutline : border;
			FillShader::Fill(r, accent ? btnAccent : btnBase);
			FillShader::Fill(Point(cx, r.Top()), Point(btnW, 1.), edge);
			FillShader::Fill(Point(cx, r.Bottom()), Point(btnW, 1.), edge);
			FillShader::Fill(Point(r.Left(), btnY), Point(1., btnH), edge);
			FillShader::Fill(Point(r.Right(), btnY), Point(1., btnH), edge);
		}
		font.Draw({label, {static_cast<int>(btnW - 8.), Alignment::CENTER}},
			Point(r.Left() + 4., btnY - 8.), accent ? bright : medium);
		AddZone(r, std::move(onClick));
	};

	const string exitLabel = (!realPlayer.IsLoaded() || result.fromInvite) ? "正式启航" : "返回星港";
	drawBtn("邀友试驾", startX, true, [this]() { OnShare(); });
	drawBtn("再次演习", center.X(), false, [this]() { OnRetry(); });
	drawBtn(exitLabel, center.X() + btnW + gap, false, [this]() { OnExit(); });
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
	ShareCodec::ShareChallenge(out);
	statusText = "已生成试驾邀请卡片（好友点击可领取新手启航补给）";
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

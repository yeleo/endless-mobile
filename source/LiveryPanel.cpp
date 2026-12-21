/* LiveryPanel.cpp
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

#include "LiveryPanel.h"

#include "Color.h"
#include "Files.h"
#include "GameData.h"
#include "Government.h"
#include "PlayerInfo.h"
#include "Point.h"
#include "Screen.h"
#include "ShareCodec.h"
#include "Ship.h"
#include "Swizzle.h"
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
#include <array>

using namespace std;

namespace {
	constexpr int SWIZZLE_COUNT = 29;

	const array<const char *, SWIZZLE_COUNT> SWIZZLE_LABELS = {
		"0 共和国赤红",
		"1 绯红洋红",
		"2 自由世界翠绿",
		"3 翡翠青蓝",
		"4 辛迪加蔚蓝",
		"5 商盟钴蓝",
		"6 海盗暗红",
		"7 纯粹绯红",
		"8 霜雾淡红",
		"9 战舰曜黑",
		"10 钛灰哑黑",
		"11 极光纯白",
		"12 冰原青辉",
		"13 深海蔚蓝",
		"14 晴空浅蓝",
		"15 暗夜青碧",
		"16 霓虹纯青",
		"17 冰雾淡青",
		"18 苔原暗绿",
		"19 脉冲纯绿",
		"20 晨曦淡绿",
		"21 琥珀暗黄",
		"22 恒星明黄",
		"23 沙尘淡黄",
		"24 暗星洋红",
		"25 等离子紫红",
		"26 雾霭淡紫",
		"27 暗金涂装",
		"28 暗影轮廓"
	};

	const array<Color, SWIZZLE_COUNT> SWATCH_COLORS = {
		Color(0.85f, 0.25f, 0.20f, 1.f),
		Color(0.82f, 0.22f, 0.55f, 1.f),
		Color(0.24f, 0.72f, 0.30f, 1.f),
		Color(0.20f, 0.72f, 0.58f, 1.f),
		Color(0.24f, 0.45f, 0.88f, 1.f),
		Color(0.26f, 0.62f, 0.86f, 1.f),
		Color(0.55f, 0.16f, 0.16f, 1.f),
		Color(0.92f, 0.18f, 0.18f, 1.f),
		Color(0.88f, 0.48f, 0.48f, 1.f),
		Color(0.16f, 0.18f, 0.22f, 1.f),
		Color(0.38f, 0.40f, 0.44f, 1.f),
		Color(0.92f, 0.94f, 0.96f, 1.f),
		Color(0.22f, 0.48f, 0.62f, 1.f),
		Color(0.18f, 0.34f, 0.90f, 1.f),
		Color(0.48f, 0.64f, 0.92f, 1.f),
		Color(0.16f, 0.46f, 0.46f, 1.f),
		Color(0.16f, 0.86f, 0.86f, 1.f),
		Color(0.52f, 0.86f, 0.86f, 1.f),
		Color(0.16f, 0.48f, 0.20f, 1.f),
		Color(0.18f, 0.84f, 0.22f, 1.f),
		Color(0.52f, 0.84f, 0.52f, 1.f),
		Color(0.62f, 0.52f, 0.16f, 1.f),
		Color(0.92f, 0.82f, 0.18f, 1.f),
		Color(0.88f, 0.82f, 0.50f, 1.f),
		Color(0.55f, 0.18f, 0.52f, 1.f),
		Color(0.88f, 0.22f, 0.82f, 1.f),
		Color(0.82f, 0.52f, 0.82f, 1.f),
		Color(0.76f, 0.52f, 0.14f, 1.f),
		Color(0.10f, 0.10f, 0.12f, 1.f)
	};

	const Swizzle *GetSwizzleByIndex(int index)
	{
		if(index < 0 || index >= SWIZZLE_COUNT)
			return nullptr;
		return GameData::Swizzles().Get(to_string(index));
	}

	int SwizzleIndexOf(const Swizzle *swizzle)
	{
		if(!swizzle)
			return 0;
		const string &name = swizzle->TrueName();
		for(int i = 0; i < SWIZZLE_COUNT; ++i)
			if(name == to_string(i))
				return i;
		return 0;
	}
}



LiveryPanel::LiveryPanel(PlayerInfo &player, const std::shared_ptr<Ship> &targetShip)
	: player(player), targetShip(targetShip)
{
	if(!this->targetShip)
		this->targetShip = player.FlagshipPtr();
	if(!this->targetShip && !player.Ships().empty())
		this->targetShip = player.Ships().front();
	if(this->targetShip && this->targetShip->CustomSwizzle())
		selectedSwizzle = SwizzleIndexOf(this->targetShip->CustomSwizzle());
	else if(this->targetShip && this->targetShip->GetSwizzle())
		selectedSwizzle = SwizzleIndexOf(this->targetShip->GetSwizzle());
}



void LiveryPanel::Draw()
{
	DrawBackdrop();
	zones.clear();
	ClearZones();

	const Font &titleFont = FontSet::Get(18);
	const Font &font = FontSet::Get(14);
	const Color &bright = *GameData::Colors().Get("bright");
	const Color &medium = *GameData::Colors().Get("medium");
	const Color &bg = *GameData::Colors().Get("panel background");
	const Color &selectedBg = *GameData::Colors().Get("panel background selected");
	const Color &cellBg = *GameData::Colors().Get("logbook sidebar");
	const Color &previewBg = *GameData::Colors().Get("shop main panel background");
	const Color &border = *GameData::Colors().Get("panel outline");
	const Color &hairline = *GameData::Colors().Get("logbook line");
	const Color activeOutline(0.75f, 0.75f, 0.75f, 1.f);
	const Color btnBase(0.08f, 0.08f, 0.08f, 1.f);
	const Color btnAccent(0.14f, 0.14f, 0.14f, 1.f);

	const double safeLeft = Screen::SafeLeft();
	const double safeRight = Screen::SafeRight();
	const double safeTop = max(Screen::SafeTop(), Screen::CapsuleAvoidTop());
	const double safeBottom = Screen::SafeBottom();
	const double availW = max(320., Screen::Width() - safeLeft - safeRight - 24.);
	const double availH = max(240., Screen::Height() - safeTop - safeBottom - 16.);
	double panelW = min(980., availW);
	double panelH = min(560., availH);
	Point center(
		Screen::Left() + safeLeft + 12. + availW * 0.5,
		Screen::Top() + safeTop + 8. + availH * 0.5);
	Rectangle frame(center, Point(panelW, panelH));
	FillShader::Fill(frame, bg);
	FillShader::Fill(Point(center.X(), frame.Top()), Point(panelW, 1.), border);
	FillShader::Fill(Point(center.X(), frame.Bottom()), Point(panelW, 1.), border);
	FillShader::Fill(Point(frame.Left(), center.Y()), Point(1., panelH), border);
	FillShader::Fill(Point(frame.Right(), center.Y()), Point(1., panelH), border);

	// Title bar.
	titleFont.Draw("星港涂装坞",
		Point(frame.Left() + 20., frame.Top() + 14.), bright);
	FillShader::Fill(Point(center.X(), frame.Top() + 44.), Point(panelW - 32., 1.), hairline);

	// Left: live ship preview area.
	double previewW = panelW * 0.34;
	double footerReserve = 62.;
	double contentTop = frame.Top() + 52.;
	double contentBottom = frame.Bottom() - footerReserve;
	double contentH = max(120., contentBottom - contentTop);
	Point previewCenter(frame.Left() + 20. + previewW * 0.5, contentTop + contentH * 0.5 - 10.);
	double previewH = max(100., contentH - 28.);
	Rectangle previewBox(previewCenter, Point(previewW, previewH));
	FillShader::Fill(previewBox, previewBg);
	FillShader::Fill(Point(previewCenter.X(), previewBox.Top()), Point(previewW, 1.), hairline);
	FillShader::Fill(Point(previewCenter.X(), previewBox.Bottom()), Point(previewW, 1.), hairline);
	FillShader::Fill(Point(previewBox.Left(), previewCenter.Y()), Point(1., previewH), hairline);
	FillShader::Fill(Point(previewBox.Right(), previewCenter.Y()), Point(1., previewH), hairline);

	if(targetShip && targetShip->GetSprite())
	{
		const Sprite *sprite = targetShip->GetSprite();
		float maxDim = max(sprite->Width(), sprite->Height());
		float zoom = maxDim > 0.f ? min(2.2f, static_cast<float>(min(previewW, previewH) - 40.) / maxDim) : 1.f;
		const Swizzle *previewSwizzle = GetSwizzleByIndex(selectedSwizzle);
		SpriteShader::Draw(sprite, previewCenter, zoom, previewSwizzle ? previewSwizzle : Swizzle::None());

		string shipName = targetShip->GivenName();
		if(shipName.empty())
			shipName = CjkDisplay::ObjectLabel("ship", targetShip->DisplayModelName());
		font.Draw({shipName, {static_cast<int>(previewW - 20.), Alignment::CENTER, Truncate::MIDDLE}},
			Point(previewBox.Left() + 10., previewBox.Bottom() - 42.), bright);
		font.Draw({SWIZZLE_LABELS[selectedSwizzle], {static_cast<int>(previewW - 20.), Alignment::CENTER, Truncate::MIDDLE}},
			Point(previewBox.Left() + 10., previewBox.Bottom() - 22.), medium);
	}
	else
	{
		font.Draw({"暂无可预览舰船", {static_cast<int>(previewW - 20.), Alignment::CENTER}},
			Point(previewBox.Left() + 10., previewCenter.Y() - 8.), medium);
	}

	// Status text directly under preview box (never overlaps bottom buttons).
	if(!statusMessage.empty())
		font.Draw({statusMessage, {static_cast<int>(previewW), Alignment::LEFT, Truncate::BACK}},
			Point(previewBox.Left(), previewBox.Bottom() + 6.), bright);

	// Right: 29 swizzle palette grid (responsive columns & cell height).
	double gridLeft = previewBox.Right() + 16.;
	double gridTop = contentTop;
	double gridW = frame.Right() - gridLeft - 16.;
	int cols = (panelH < 500.) ? 5 : 3;
	int rows = (SWIZZLE_COUNT + cols - 1) / cols;
	double cellGapX = 6.;
	double cellGapY = 5.;
	double cellW = (gridW - cellGapX * (cols - 1)) / cols;
	double cellH = min(34., max(22., (contentH - cellGapY * (rows - 1)) / rows));

	for(int i = 0; i < SWIZZLE_COUNT; ++i)
	{
		int col = i % cols;
		int row = i / cols;
		Point cellCenter(gridLeft + col * (cellW + cellGapX) + cellW * 0.5,
			gridTop + row * (cellH + cellGapY) + cellH * 0.5);
		Rectangle cellRect(cellCenter, Point(cellW, cellH));
		bool active = (i == selectedSwizzle);
		FillShader::Fill(cellRect, active ? selectedBg : cellBg);
		if(active)
		{
			FillShader::Fill(Point(cellCenter.X(), cellRect.Top()), Point(cellW, 1.), activeOutline);
			FillShader::Fill(Point(cellCenter.X(), cellRect.Bottom()), Point(cellW, 1.), activeOutline);
			FillShader::Fill(Point(cellRect.Left(), cellCenter.Y()), Point(2., cellH), activeOutline);
			FillShader::Fill(Point(cellRect.Right(), cellCenter.Y()), Point(1., cellH), activeOutline);
		}
		else
		{
			FillShader::Fill(Point(cellCenter.X(), cellRect.Bottom()), Point(cellW, 1.), hairline);
		}

		double swatchSize = min(14., cellH - 10.);
		Point swatchCenter(cellRect.Left() + swatchSize * 0.5 + 7., cellCenter.Y());
		FillShader::Fill(Rectangle(swatchCenter, Point(swatchSize + 2., swatchSize + 2.)), hairline);
		FillShader::Fill(Rectangle(swatchCenter, Point(swatchSize, swatchSize)), SWATCH_COLORS[i]);

		font.Draw({SWIZZLE_LABELS[i], {static_cast<int>(cellW - swatchSize - 16.), Alignment::LEFT, Truncate::BACK}},
			Point(cellRect.Left() + swatchSize + 12., cellCenter.Y() - 8.), active ? bright : medium);

		zones.push_back({cellRect, i, 0});
		AddZone(cellRect, [this, i]() { selectedSwizzle = i; statusMessage.clear(); });
	}

	// Footer separator & native action buttons.
	FillShader::Fill(Point(center.X(), frame.Bottom() - 52.), Point(panelW - 32., 1.), hairline);
	const Sprite *wideBtn = SpriteSet::Get("ui/wide button");
	double btnY = frame.Bottom() - 26.;
	double btnH = 30.;
	double btnGap = 10.;
	double btnW = min(124., (panelW - 40. - btnGap * 4.) / 5.);
	double rightEdge = frame.Right() - 20.;

	auto drawBtn = [&](const string &label, double cx, int action, bool accent) {
		Rectangle r(Point(cx, btnY), Point(btnW, btnH));
		if(wideBtn && wideBtn->IsLoaded() && wideBtn->Width() > 20.f && wideBtn->Height() > 20.f)
		{
			// Draw native ui/wide button centered at button rect.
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
		zones.push_back({r, -1, action});
		AddZone(r, [this, action]() {
			if(action == 1)
				ApplySwizzle(selectedSwizzle, false);
			else if(action == 2)
				ApplySwizzle(selectedSwizzle, true);
			else if(action == 3)
				ResetDefault();
			else if(action == 4)
				GetUI().Pop(this);
			else if(action == 5)
			{
				SharePayload p;
				p.mode = "trial";
				p.shipName = targetShip ? targetShip->TrueModelName() : "Sparrow";
				p.swizzle = selectedSwizzle;
				p.seed = static_cast<uint32_t>((selectedSwizzle + 1) * 0x9e3779b9u);
				if(player.IsLoaded())
					p.captainName = CjkDisplay::FormatPilotName(player.FirstName(), player.LastName());
				p.giftId = ShareCodec::GenerateGiftId(p.seed);
				GetUI().Push(new TacticalDrillPanel(player, GetUI(), p, targetShip, false));
			}
		});
	};

	drawBtn("返回", rightEdge - btnW * 0.5, 4, false);
	drawBtn("恢复默认", rightEdge - btnW * 1.5 - btnGap, 3, false);
	drawBtn("应用至全舰队", rightEdge - btnW * 2.5 - btnGap * 2, 2, false);
	drawBtn("战术演习", rightEdge - btnW * 3.5 - btnGap * 3, 5, false);
	drawBtn("应用至本舰", rightEdge - btnW * 4.5 - btnGap * 4, 1, true);
}



bool LiveryPanel::KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress)
{
	if(key == SDLK_ESCAPE || key == SDLK_AC_BACK || key == 'l')
	{
		GetUI().Pop(this);
		return true;
	}
	else if(key == SDLK_LEFT || key == SDLK_UP)
	{
		selectedSwizzle = (selectedSwizzle + SWIZZLE_COUNT - 1) % SWIZZLE_COUNT;
		return true;
	}
	else if(key == SDLK_RIGHT || key == SDLK_DOWN)
	{
		selectedSwizzle = (selectedSwizzle + 1) % SWIZZLE_COUNT;
		return true;
	}
	else if(key == SDLK_RETURN)
	{
		ApplySwizzle(selectedSwizzle, false);
		return true;
	}
	return false;
}



bool LiveryPanel::Click(int x, int y, MouseButton button, int clicks)
{
	if(button != MouseButton::LEFT)
		return false;

	Point p(x, y);
	for(const HitZone &z : zones)
	{
		if(!z.rect.Contains(p))
			continue;
		if(z.action == 0 && z.swizzleIndex >= 0)
		{
			selectedSwizzle = z.swizzleIndex;
			statusMessage.clear();
		}
		else if(z.action == 1)
			ApplySwizzle(selectedSwizzle, false);
		else if(z.action == 2)
			ApplySwizzle(selectedSwizzle, true);
		else if(z.action == 3)
			ResetDefault();
		else if(z.action == 4)
			GetUI().Pop(this);
		else if(z.action == 5)
		{
			SharePayload p;
			p.mode = "trial";
			p.shipName = targetShip ? targetShip->TrueModelName() : "Sparrow";
			p.swizzle = selectedSwizzle;
			p.seed = static_cast<uint32_t>((selectedSwizzle + 1) * 0x9e3779b9u);
			if(player.IsLoaded())
				p.captainName = CjkDisplay::FormatPilotName(player.FirstName(), player.LastName());
			p.giftId = ShareCodec::GenerateGiftId(p.seed);
			GetUI().Push(new TacticalDrillPanel(player, GetUI(), p, targetShip, false));
		}
		return true;
	}
	return true;
}



void LiveryPanel::ApplySwizzle(int swizzleIndex, bool wholeFleet)
{
	const Swizzle *swizzle = GetSwizzleByIndex(swizzleIndex);
	if(!swizzle)
		return;

	if(wholeFleet)
	{
		for(const auto &ship : player.Ships())
			if(ship)
				ship->SetCustomSwizzle(swizzle);
		statusMessage = string("已为全舰队应用「") + SWIZZLE_LABELS[swizzleIndex] + "」涂装。";
	}
	else if(targetShip)
	{
		targetShip->SetCustomSwizzle(swizzle);
		statusMessage = string("已应用「") + SWIZZLE_LABELS[swizzleIndex] + "」涂装。";
	}
	player.Save();
	Files::SyncSaves();
}



void LiveryPanel::ResetDefault()
{
	if(targetShip)
		targetShip->SetCustomSwizzle(nullptr);
	selectedSwizzle = 0;
	statusMessage = "已恢复本舰默认势力涂装。";
	player.Save();
	Files::SyncSaves();
}

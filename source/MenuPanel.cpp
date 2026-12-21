/* MenuPanel.cpp
Copyright (c) 2014 by Michael Zahniser

Endless Sky is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version.

Endless Sky is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details.

You should have received a copy of the GNU General Public License along with
this program. If not, see <https://www.gnu.org/licenses/>.
*/

#include "MenuPanel.h"

#include "audio/Audio.h"
#include "Command.h"
#include "Files.h"
#include "text/DisplayLabel.h"
#include "text/DisplayText.h"
#include "text/Font.h"
#include "text/FontSet.h"
#include "text/Format.h"
#include "GameData.h"
#include "GamerulesPanel.h"
#include "Information.h"
#include "InputMode.h"
#include "Interface.h"
#include "LoadPanel.h"
#include "Logger.h"
#include "MainPanel.h"
#include "pi.h"
#include "PilotProfile.h"
#include "PlayerInfo.h"
#include "Point.h"
#include "PreferencesPanel.h"
#include "SavedGame.h"
#include "Screen.h"
#include "ShareCodec.h"
#include "Ship.h"
#include "shader/FillShader.h"
#include "shader/SpriteShader.h"
#include "shader/StarField.h"
#include "StartConditionsPanel.h"
#include "System.h"
#include "TacticalDrill.h"
#include "image/Sprite.h"
#include "image/SpriteSet.h"
#include "text/Alignment.h"
#include "text/Truncate.h"
#include "UI.h"

#ifdef __ANDROID__
#include "AndroidFile.h"
#endif
#ifdef __EMSCRIPTEN__
#include <emscripten.h>
#endif

#include "opengl.h"

#include <algorithm>
#include <cassert>
#include <cmath>

using namespace std;

namespace {
	const int SCROLL_MOD = 2;
	int scrollSpeed = 1;
	bool showCreditsWarning = true;
}



MenuPanel::MenuPanel(PlayerInfo &player, UI &gamePanels)
	: player(player), gamePanels(gamePanels), mainMenuUi(GameData::Interfaces().Get("main menu"))
{
	assert(GameData::IsLoaded() && "MenuPanel should only be created after all data is fully loaded");
	SetIsFullScreen(true);

	if(mainMenuUi->GetBox("credits").Dimensions())
	{
		for(const auto &source : GameData::Sources())
		{
			auto credit = Format::Split(Files::Read(source / "credits.txt"), "\n");
			if((credit.size() > 1) || !credit.front().empty())
			{
				credits.insert(credits.end(), credit.begin(), credit.end());
				credits.insert(credits.end(), 15, "");
			}
		}
		// Remove the last 15 lines, as there is already a gap at the beginning of the credits.
		credits.resize(credits.size() - 15);
	}
	else if(showCreditsWarning)
	{
		Logger::Log("Interface \"main menu\" does not contain a box for \"credits\".", Logger::Level::WARNING);
		showCreditsWarning = false;
	}

	if(gamePanels.IsEmpty())
	{
		gamePanels.Push(new MainPanel(player));
		// It takes one step to figure out the planet panel should be created, and
		// another step to actually place it. So, take two steps to avoid a flicker.
		gamePanels.StepAll();
		gamePanels.StepAll();
	}

	if(!scrollSpeed)
		scrollSpeed = 1;

	xSpeed = mainMenuUi->GetValue("x speed");
	ySpeed = mainMenuUi->GetValue("y speed");
	yAmplitude = mainMenuUi->GetValue("y amplitude");
	returnPos = GameData::GetBackgroundPosition();
	GameData::SetBackgroundPosition(Point());

	// When the player is in the menu, pause the game sounds.
	Audio::Pause();
}



MenuPanel::~MenuPanel()
{
	Audio::Resume();
	GameData::SetBackgroundPosition(returnPos);
}



void MenuPanel::Step()
{
#ifdef __EMSCRIPTEN__
	if(!ShareCodec::HasPendingInvite())
	{
		EM_ASM({
			var g = typeof globalThis !== 'undefined' ? globalThis : window;
			if (g && typeof g.__esFlushPendingInvite === 'function') {
				g.__esFlushPendingInvite();
			}
		});
	}
#endif
	if(Preferences::Has("Animate main menu background"))
	{
		GameData::StepBackground(Point(xSpeed, yAmplitude * sin(animation * TO_RAD)));
		animation += ySpeed;
	}
	else
		GameData::StepBackground(Point());
	if(GetUI().IsTop(this) && !scrollingPaused)
	{
		scroll += scrollSpeed;
		if(scroll < 0)
			scroll = (20 * static_cast<long long int>(credits.size()) + 299) * SCROLL_MOD;
		if(scroll >= (20 * static_cast<long long int>(credits.size()) + 300) * SCROLL_MOD)
			scroll = 0;
	}
}



void MenuPanel::Draw()
{
	glClear(GL_COLOR_BUFFER_BIT);
	GameData::Background().Draw(Point());

	Information info;
	if(player.IsLoaded() && !player.IsDead())
	{
		if(!player.Pilot()->IsLocked() || !player.GetPlanet())
			info.SetCondition("can load");
		else
			info.SetCondition("no pilot loaded");
		SavedGame(player).PopulateInfo(info);
	}
	else if(player.IsLoaded())
	{
		if(player.Pilot()->IsLocked())
			info.SetCondition("no pilot loaded");
		else
			info.SetCondition("pilot dead");
		info.SetString("pilot", CjkDisplay::FormatPilotName(player.FirstName(), player.LastName()));
		info.SetString("ship", "You have died.");
	}
	else
	{
		info.SetCondition("no pilot loaded");
		info.SetString("pilot", "No Pilot Loaded");
	}
	if(player.IsLoaded() && !player.Pilot()->IsLocked() && !player.Pilot()->GetGamerules().LockGamerules()
		&& !InputMode::IsMinigameSandbox() && !InputMode::IsTouch())
		info.SetCondition("gamerules unlocked");

#ifdef GAME_DISPLAY_VERSION
	info.SetString("game version", GAME_DISPLAY_VERSION);
#elif defined(ENDLESS_SKY_VERSION)
	info.SetString("game version", ENDLESS_SKY_VERSION);
#else
	info.SetString("game version", "engineering build");
#endif
#ifdef __EMSCRIPTEN__
	info.SetCondition("web minigame");
#endif

	GameData::Interfaces().Get("menu background")->Draw(info, this);
	mainMenuUi->Draw(info, this);
	GameData::Interfaces().Get("menu player info")->Draw(info, this);

	if(!credits.empty())
		DrawCredits();

	// Native dark-starship invite modal when launched/resumed with ?invite=...
	if(ShareCodec::HasPendingInvite() && GetUI().IsTop(this))
	{
		ClearZones();
		const SharePayload &inv = ShareCodec::PeekPendingInvite();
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

		FillShader::Fill(Point(0., 0.), Point(Screen::Width(), Screen::Height()), Color(0.f, 0.f, 0.f, 0.65f));

		const double safeLeft = Screen::SafeLeft();
		const double safeRight = Screen::SafeRight();
		const double safeTop = max(Screen::SafeTop(), Screen::CapsuleAvoidTop());
		const double safeBottom = Screen::SafeBottom();
		const double availW = max(320., Screen::Width() - safeLeft - safeRight - 32.);
		const double availH = max(200., Screen::Height() - safeTop - safeBottom - 24.);
		const double modalW = min(500., availW);
		const double modalH = min(230., availH);
		const Point center(
			Screen::Left() + safeLeft + 16. + availW * 0.5,
			Screen::Top() + safeTop + 12. + availH * 0.5);
		const Rectangle frame(center, Point(modalW, modalH));

		FillShader::Fill(frame, bg);
		FillShader::Fill(Point(center.X(), frame.Top()), Point(modalW, 1.), border);
		FillShader::Fill(Point(center.X(), frame.Bottom()), Point(modalW, 1.), border);
		FillShader::Fill(Point(frame.Left(), center.Y()), Point(1., modalH), border);
		FillShader::Fill(Point(frame.Right(), center.Y()), Point(1., modalH), border);

		const string captain = inv.captainName.empty() ? "星际舰长" : inv.captainName;
		const string shipLabel = CjkDisplay::ObjectLabel("ship", inv.shipName);
		titleFont.Draw({"星港战术演习 · 登舰邀约", {static_cast<int>(modalW - 36.), Alignment::CENTER}},
			Point(frame.Left() + 18., frame.Top() + 18.), bright);
		FillShader::Fill(Point(center.X(), frame.Top() + 48.), Point(modalW - 36., 1.), hairline);

		font.Draw({"舰长【" + captain + "】邀你试驾旗舰【" + shipLabel + "】",
			{static_cast<int>(modalW - 40.), Alignment::CENTER, Truncate::MIDDLE}},
			Point(frame.Left() + 20., frame.Top() + 68.), bright);
		if(inv.timeTenths > 0)
			font.Draw({"目标清剿纪录：" + ShareCodec::FormatTenths(inv.timeTenths) + "（含涂装 #" + to_string(inv.swizzle) + "）",
				{static_cast<int>(modalW - 40.), Alignment::CENTER}},
				Point(frame.Left() + 20., frame.Top() + 98.), medium);
		else
			font.Draw({"演习配置：涂装 #" + to_string(inv.swizzle) + "（不影响正式存档）",
				{static_cast<int>(modalW - 40.), Alignment::CENTER}},
				Point(frame.Left() + 20., frame.Top() + 98.), medium);
		if(!inv.giftId.empty())
			font.Draw({"正式启航可领取一次性 25,000 信用点新手启航补给",
				{static_cast<int>(modalW - 40.), Alignment::CENTER}},
				Point(frame.Left() + 20., frame.Top() + 124.), dim);

		FillShader::Fill(Point(center.X(), frame.Bottom() - 60.), Point(modalW - 36., 1.), hairline);
		const Sprite *wideBtn = SpriteSet::Get("ui/wide button");
		const double btnY = frame.Bottom() - 30.;
		const double btnH = 34.;
		const double gap = 16.;
		const double btnW = min(180., (modalW - 40. - gap) * 0.5);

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

		drawBtn("立刻登舰试驾", center.X() - (btnW + gap) * 0.5, true, [this]() {
			SharePayload p = ShareCodec::ConsumePendingInvite();
			if(!p.giftId.empty() && !player.IsLoaded())
				ShareCodec::SetPendingGiftClaim(p.giftId);
			GetUI().Push(new TacticalDrillPanel(player, gamePanels, p, nullptr, true));
		});
		drawBtn("暂不试驾", center.X() + (btnW + gap) * 0.5, false, []() {
			ShareCodec::ClearPendingInvite();
		});
	}
}



bool MenuPanel::KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress)
{
	if(ShareCodec::HasPendingInvite())
	{
		if(key == SDLK_ESCAPE || key == SDLK_AC_BACK)
			ShareCodec::ClearPendingInvite();
		return true;
	}
	bool canEnterPlayer = player.IsLoaded() && (!player.Pilot()->IsLocked()
		|| (!player.IsDead() && !player.GetPlanet()));
	if((key == 'e' || command.Has(Command::MENU) || key == SDLK_AC_BACK) && canEnterPlayer)
	{
		gamePanels.CanSave(true);
		GetUI().PopThrough(this);
		return true;
	}
	else if(key == 'r' && player.IsLoaded() && player.IsDead() && !player.Pilot()->IsLocked())
	{
		// First, make sure the previous MainPanel has been deleted.
		gamePanels.Reset();
		gamePanels.CanSave(true);

		player.Reload();

		GetUI().PopThrough(GetUI().Root().get());
		gamePanels.Push(new MainPanel(player));
		// It takes one step to figure out the planet panel should be created, and
		// another step to actually place it. So, take two steps to avoid a flicker.
		gamePanels.StepAll();
		gamePanels.StepAll();
	}
	else if(key == 'p')
		GetUI().Push(new PreferencesPanel(player));
	else if(key == 'l' || key == 'm')
		GetUI().Push(new LoadPanel(player, gamePanels));
	else if(key == 'n' && (!player.IsLoaded() || (player.Pilot()->IsLocked() && player.IsDead())))
	{
		// If no player is loaded, the "Enter Ship" button becomes "New Pilot."
		// Request that the player chooses a start scenario.
		// StartConditionsPanel also handles the case where there's no scenarios.
		GetUI().Push(new StartConditionsPanel(player, gamePanels, GameData::StartOptions(), nullptr));
	}
	else if(key == 'g' && !InputMode::IsMinigameSandbox() && !InputMode::IsTouch()
		&& canEnterPlayer && !player.Pilot()->GetGamerules().LockGamerules())
	{
		GamerulesPanel *panel = new GamerulesPanel(player.Pilot()->GetGamerules(), true);
		panel->SetCallback(player.Pilot().get(), &PilotProfile::Save);
		GetUI().Push(panel);
	}
#ifndef __EMSCRIPTEN__
	else if(key == 'q')
	{
		GetUI().Quit();
		return true;
	}
#endif
	else if(key == ' ')
		scrollingPaused = !scrollingPaused;
	else if(key == SDLK_DOWN)
		scrollSpeed += 1;
	else if(key == SDLK_UP)
		scrollSpeed -= 1;
	else
		return false;

	UI::PlaySound(UI::UISound::NORMAL);
	return true;
}



bool MenuPanel::Click(int x, int y, MouseButton button, int clicks)
{
	if(ShareCodec::HasPendingInvite())
		return true;
	if(button != MouseButton::LEFT)
		return false;

	// Double clicking on the credits pauses/resumes the credits scroll.
	if(clicks == 2 && mainMenuUi->GetBox("credits").Contains(Point(x, y)))
	{
		scrollingPaused = !scrollingPaused;
		return true;
	}

	if(GameData::Interfaces().Get("menu background")->GetBox("version box").Contains(Point(x, y)))
	{
		if(clicks == 1)
		{
#ifdef GAME_DISPLAY_VERSION
			SDL_SetClipboardText(GAME_DISPLAY_VERSION);
#elif defined(ENDLESS_SKY_VERSION)
			SDL_SetClipboardText(ENDLESS_SKY_VERSION);
#endif
		}
		else if(clicks == 2)
		{
#ifdef __ANDROID__
			std::string errors = Files::Read(Files::Config() / "errors.txt");
			AndroidFile f;
			f.SaveFile("errors.txt", errors);
#endif
		}
	}

	return false;
}



void MenuPanel::DrawCredits() const
{
	const Font &font = FontSet::Get(14);
	const auto creditsRect = mainMenuUi->GetBox("credits");
	const int top = static_cast<int>(creditsRect.Top());
	const int bottom = static_cast<int>(creditsRect.Bottom());
	int y = bottom + 5 - scroll / SCROLL_MOD;
	for(const string &line : credits)
	{
		float fade = 1.f;
		if(y < top + 20)
			fade = max(0.f, (y - top) / 20.f);
		else if(y > bottom - 20)
			fade = max(0.f, (bottom - y) / 20.f);
		if(fade)
		{
			Color color(((line.empty() || line[0] == ' ') ? .2f : .4f) * fade, 0.f);
			font.Draw(line, Point(creditsRect.Left(), y), color);
		}
		y += 20;
	}
}
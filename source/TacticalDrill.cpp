/* TacticalDrill.cpp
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

#include "TacticalDrill.h"

#include "Angle.h"
#include "audio/Audio.h"
#include "Color.h"
#include "Command.h"
#include "DrillResultPanel.h"
#include "Engine.h"
#include "GameData.h"
#include "Government.h"
#include "Information.h"
#include "InputMode.h"
#include "Interface.h"
#include "NPC.h"
#include "opengl.h"
#include "PlayerInfo.h"
#include "Point.h"
#include "Preferences.h"
#include "Screen.h"
#include "Ship.h"
#include "Swizzle.h"
#include "System.h"
#include "UI.h"
#include "shader/FillShader.h"
#include "text/Alignment.h"
#include "text/DisplayLabel.h"
#include "text/DisplayText.h"
#include "text/Font.h"
#include "text/FontSet.h"

#include <algorithm>
#include <cmath>
#include <list>
#include <string>

using namespace std;

namespace {
	uint32_t NextRand(uint32_t &state)
	{
		if(state == 0)
			state = 0x6d2b79f5u;
		state ^= state << 13;
		state ^= state >> 17;
		state ^= state << 5;
		return state;
	}

	const Swizzle *GetSwizzleByIndex(int index)
	{
		index = max(0, min(28, index));
		return GameData::Swizzles().Get(to_string(index));
	}
}



TacticalDrillPanel::TacticalDrillPanel(PlayerInfo &realPlayer, UI &gamePanels,
	const SharePayload &payload,
	const shared_ptr<Ship> &templateShip,
	bool fromInvite)
	: realPlayer(realPlayer), gamePanels(gamePanels), payload(payload), fromInvite(fromInvite)
{
	SetIsFullScreen(true);
	savedBgPos = GameData::GetBackgroundPosition();
	savedHaze = GameData::GetHaze();
	Audio::Resume();
	if(this->payload.seed == 0)
		this->payload.seed = 0x20261221u;
	if(this->payload.shipName.empty())
		this->payload.shipName = "Sparrow";
	if(this->payload.giftId.empty())
		this->payload.giftId = ShareCodec::GenerateGiftId(this->payload.seed);
	SetupSandbox(templateShip);
}



TacticalDrillPanel::~TacticalDrillPanel()
{
	if(sandboxEngine)
	{
		sandboxEngine->Wait();
		if(sandboxEngine->IsPaused())
			Audio::Resume();
	}
	Audio::Pause();
	GameData::SetBackgroundPosition(savedBgPos);
	GameData::SetHaze(savedHaze, false);
}



void TacticalDrillPanel::SetupSandbox(const shared_ptr<Ship> &templateShip)
{
	sandboxPlayer = make_unique<PlayerInfo>();
	// Never save this sandbox player!
	sandboxPlayer->StartTransaction();

	const System *system = GameData::Systems().Find("Sol");
	if(!system)
		system = GameData::Systems().Find("Rutilicus");
	if(!system && !GameData::Systems().empty())
		system = &GameData::Systems().begin()->second;
	if(system)
		sandboxPlayer->SetSystem(*system, false);

	// Create flagship clone via GiftShip into sandboxPlayer (never saved).
	const Ship *model = GameData::Ships().Find(payload.shipName);
	if(!model && templateShip)
	{
		model = GameData::Ships().Find(templateShip->TrueModelName());
		payload.shipName = templateShip->TrueModelName();
	}
	if(!model)
		model = GameData::Ships().Find("Sparrow");
	if(!model && !GameData::Ships().empty())
		model = &GameData::Ships().begin()->second;

	const Ship *sourceModel = templateShip ? templateShip.get() : model;
	if(sourceModel)
		sandboxPlayer->GiftShip(sourceModel, CjkDisplay::ObjectLabel("ship", payload.shipName), "drill_flagship");

	shared_ptr<Ship> flagship = sandboxPlayer->FlagshipPtr();
	if(flagship)
	{
		flagship->SetGivenName(CjkDisplay::ObjectLabel("ship", payload.shipName));
		flagship->SetGovernment(GameData::PlayerGovernment());
		if(const Swizzle *sw = GetSwizzleByIndex(payload.swizzle))
			flagship->SetCustomSwizzle(sw);
		flagship->SetSystem(system);
		flagship->Place(Point(0., 0.), Point(0., 0.), Angle(0.));
		flagship->Recharge();
	}

	sandboxEngine = make_unique<Engine>(*sandboxPlayer, true);
	sandboxEngine->Place();

	// Spawn deterministic pirate squad of 3-5 ships scaled by flagship mass.
	uint32_t rng = payload.seed;
	double mass = flagship ? flagship->Mass() : 100.;
	vector<const char *> pool;
	int squadCount = 3;
	if(mass >= 500.)
	{
		squadCount = 5;
		pool = {"Quicksilver", "Headhunter", "Raven", "Splinter", "Hawk"};
	}
	else if(mass >= 200.)
	{
		squadCount = 4;
		pool = {"Fury", "Quicksilver", "Hawk", "Berserker"};
	}
	else
	{
		squadCount = 3;
		pool = {"Sparrow", "Wasp", "Fury"};
	}

	const Government *pirateGov = GameData::Governments().Find("Pirate");
	if(!pirateGov)
		pirateGov = GameData::Governments().Find("Author");

	enemyShips.clear();
	for(int i = 0; i < squadCount; ++i)
	{
		const char *enemyModelName = pool[NextRand(rng) % pool.size()];
		const Ship *enemyModel = GameData::Ships().Find(enemyModelName);
		if(!enemyModel)
			enemyModel = model;
		if(!enemyModel)
			continue;

		auto enemy = make_shared<Ship>(*enemyModel);
		enemy->SetGivenName("袭扰舰 " + to_string(i + 1));
		if(pirateGov)
			enemy->SetGovernment(pirateGov);
		enemy->SetSystem(system);
		double theta = (2. * 3.14159265358979323846 * i) / squadCount + 0.3;
		double dist = 520. + static_cast<double>(NextRand(rng) % 240);
		enemy->Place(Point(cos(theta) * dist, sin(theta) * dist), Point(0., 0.), Angle(theta * 180. / 3.14159265 + 180.));
		enemy->Recharge();
		enemyShips.push_back(enemy);
		sandboxEngine->AddShip(enemy);
	}
	totalEnemies = static_cast<int>(enemyShips.size());

	// Pre-warm the first double-buffered frame so frame 1 is never empty/ghosted.
	sandboxEngine->Go();
	sandboxEngine->Wait();
	sandboxEngine->Step(true);
	sandboxEngine->Go();
}



int TacticalDrillPanel::CountLivingEnemies() const
{
	int alive = 0;
	for(const auto &s : enemyShips)
		if(s && !s->IsDestroyed() && !s->IsDisabled())
			++alive;
	return alive;
}



uint32_t TacticalDrillPanel::ElapsedTenths() const
{
	// 60 simulation steps per second -> 6 steps per 0.1s.
	return static_cast<uint32_t>(stepCount / 6);
}



void TacticalDrillPanel::Step()
{
	if(finished || !sandboxEngine || !sandboxPlayer)
		return;

	sandboxEngine->Wait();
	bool isActive = GetUI().IsTop(this);
	if(isActive)
		++stepCount;

	// Gentle auto-aim assist: lock nearest living enemy if player has no target.
	Ship *flagship = sandboxPlayer->Flagship();
	if(flagship && !flagship->GetTargetShip())
	{
		shared_ptr<Ship> nearest;
		double bestDist = 1e12;
		for(const auto &e : enemyShips)
		{
			if(!e || e->IsDestroyed() || e->IsDisabled())
				continue;
			double d = e->Position().Distance(flagship->Position());
			if(d < bestDist)
			{
				bestDist = d;
				nearest = e;
			}
		}
		if(nearest)
			flagship->SetTargetShip(nearest);
	}

	if(isActive)
	{
		Command zoneCommands = GetUI().ZoneCommands();
		if(!(zoneCommands == Command()))
			Command::InjectOnceNoEvent(zoneCommands);
	}
	sandboxEngine->Step(isActive);
	if(isActive)
		sandboxEngine->Go();

	int alive = CountLivingEnemies();
	if(exitRequested)
	{
		FinishDrill(alive == 0 && totalEnemies > 0);
		return;
	}
	if(totalEnemies > 0 && alive == 0)
	{
		FinishDrill(true);
		return;
	}
	if(flagship && flagship->IsDestroyed())
	{
		FinishDrill(false);
		return;
	}
}



void TacticalDrillPanel::Draw()
{
	glClearColor(0.f, 0.f, 0.f, 1.f);
	glClear(GL_COLOR_BUFFER_BIT);
	if(!sandboxEngine)
		return;
	sandboxEngine->Draw();
	ClearZones();

	const Font &font = FontSet::Get(14);
	const Color &bright = *GameData::Colors().Get("bright");
	const Color &medium = *GameData::Colors().Get("medium");
	const Color &bg = *GameData::Colors().Get("panel background");
	const Color &border = *GameData::Colors().Get("panel outline");

	const double safeLeft = Screen::SafeLeft();
	const double safeRight = Screen::SafeRight();
	const double safeTop = max(Screen::SafeTop(), Screen::CapsuleAvoidTop());

	const int alive = CountLivingEnemies();
	const string status = "战术演习 · 剩余敌舰 " + to_string(alive) + "/" + to_string(totalEnemies)
		+ " · 用时 " + ShareCodec::FormatTenths(ElapsedTenths());

	const double barW = min(460., Screen::Width() - safeLeft - safeRight - 140.);
	const double barH = 30.;
	const double barCx = Screen::Left() + safeLeft + (Screen::Width() - safeLeft - safeRight) * 0.5 - 50.;
	const double barCy = Screen::Top() + safeTop + 20.;
	const Rectangle barRect(Point(barCx, barCy), Point(max(240., barW), barH));

	FillShader::Fill(barRect, bg);
	FillShader::Fill(Point(barCx, barRect.Top()), Point(barRect.Width(), 1.), border);
	FillShader::Fill(Point(barCx, barRect.Bottom()), Point(barRect.Width(), 1.), border);
	FillShader::Fill(Point(barRect.Left(), barCy), Point(1., barH), border);
	FillShader::Fill(Point(barRect.Right(), barCy), Point(1., barH), border);
	font.Draw({status, {static_cast<int>(barRect.Width() - 12.), Alignment::CENTER}},
		Point(barRect.Left() + 6., barCy - 8.), bright);

	// Exit button right next to the status bar.
	const double exitW = 86.;
	const double exitCx = barRect.Right() + 12. + exitW * 0.5;
	const Rectangle exitRect(Point(exitCx, barCy), Point(exitW, barH));
	FillShader::Fill(exitRect, bg);
	FillShader::Fill(Point(exitCx, exitRect.Top()), Point(exitW, 1.), border);
	FillShader::Fill(Point(exitCx, exitRect.Bottom()), Point(exitW, 1.), border);
	FillShader::Fill(Point(exitRect.Left(), barCy), Point(1., barH), border);
	FillShader::Fill(Point(exitRect.Right(), barCy), Point(1., barH), border);
	font.Draw({"结束演习", {static_cast<int>(exitW - 8.), Alignment::CENTER}},
		Point(exitRect.Left() + 4., barCy - 8.), medium);
	AddZone(exitRect, [this]() { exitRequested = true; });

	if(InputMode::IsTouch())
	{
		const Interface *mapButtonUi = GameData::Interfaces().Get("main buttons");
		if(mapButtonUi)
		{
			Information info;
			Ship *flagship = sandboxPlayer ? sandboxPlayer->Flagship() : nullptr;
			if(flagship && flagship->GetTargetShip() && !flagship->GetTargetShip()->IsYours())
				info.SetCondition("can attack");
			if(Preferences::Has("Onscreen Joystick"))
				info.SetCondition("onscreen joystick");
			mapButtonUi->Draw(info, this);
		}
	}
}



bool TacticalDrillPanel::KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress)
{
	if(key == SDLK_ESCAPE || key == SDLK_AC_BACK)
	{
		exitRequested = true;
		return true;
	}
	if(sandboxEngine)
		sandboxEngine->GiveCommand(command);
	return true;
}



bool TacticalDrillPanel::Click(int x, int y, MouseButton button, int clicks)
{
	if(sandboxEngine && button == MouseButton::LEFT)
		sandboxEngine->LeftClick(Point(x, y), false, false, clicks);
	return true;
}



bool TacticalDrillPanel::FingerDown(int x, int y, int fid)
{
	if(sandboxEngine)
		return sandboxEngine->FingerDown(Point(x, y), fid);
	return true;
}



bool TacticalDrillPanel::FingerMove(int x, int y, int fid)
{
	if(sandboxEngine)
		return sandboxEngine->FingerMove(Point(x, y), fid);
	return true;
}



bool TacticalDrillPanel::FingerUp(int x, int y, int fid)
{
	if(sandboxEngine)
		return sandboxEngine->FingerUp(Point(x, y), fid);
	return true;
}



void TacticalDrillPanel::FinishDrill(bool victory)
{
	if(finished)
		return;
	finished = true;

	DrillResult res;
	res.payload = payload;
	res.elapsedTenths = ElapsedTenths();
	res.total = totalEnemies;
	res.defeated = max(0, totalEnemies - CountLivingEnemies());
	res.victory = victory;
	res.fromInvite = fromInvite;
	res.targetTimeTenths = payload.timeTenths;

	GetUI().Pop(this);
	GetUI().Push(new DrillResultPanel(realPlayer, gamePanels, std::move(res)));
}

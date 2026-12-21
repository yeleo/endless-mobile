/* TacticalDrill.h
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

#pragma once

#include "Panel.h"
#include "Point.h"
#include "ShareCodec.h"

#include <cstdint>
#include <memory>
#include <vector>

class Engine;
class PlayerInfo;
class Ship;
class Sprite;
class UI;



// Memory-isolated "Starport Tactical Drill" arena.
// Runs in a temporary PlayerInfo + Engine sandbox so it NEVER touches the
// player's real save file, credits, fleet, missions, or death state.
class TacticalDrillPanel : public Panel {
public:
	TacticalDrillPanel(PlayerInfo &realPlayer, UI &gamePanels,
		const SharePayload &payload,
		const std::shared_ptr<Ship> &templateShip = nullptr,
		bool fromInvite = false);
	virtual ~TacticalDrillPanel() override;

	virtual void Step() override;
	virtual void Draw() override;


protected:
	virtual bool KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress) override;
	virtual bool Click(int x, int y, MouseButton button, int clicks) override;
	virtual bool FingerDown(int x, int y, int fid) override;
	virtual bool FingerMove(int x, int y, int fid) override;
	virtual bool FingerUp(int x, int y, int fid) override;


private:
	void SetupSandbox(const std::shared_ptr<Ship> &templateShip);
	void FinishDrill(bool victory);
	int CountLivingEnemies() const;
	uint32_t ElapsedTenths() const;


private:
	PlayerInfo &realPlayer;
	UI &gamePanels;
	SharePayload payload;
	bool fromInvite = false;

	std::unique_ptr<PlayerInfo> sandboxPlayer;
	std::unique_ptr<Engine> sandboxEngine;
	std::vector<std::shared_ptr<Ship>> enemyShips;

	int totalEnemies = 0;
	int stepCount = 0;
	bool finished = false;
	bool exitRequested = false;

	Point savedBgPos;
	const Sprite *savedHaze = nullptr;
};

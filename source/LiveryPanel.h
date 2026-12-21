/* LiveryPanel.h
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
#include "Rectangle.h"

#include <memory>
#include <string>
#include <vector>

class PlayerInfo;
class Ship;



// Free hangar livery dock panel exposing all 29 native swizzles (0-28)
// with live ship preview and per-ship / fleet-wide / default application.
class LiveryPanel : public Panel {
public:
	LiveryPanel(PlayerInfo &player, const std::shared_ptr<Ship> &targetShip);

	virtual void Draw() override;


protected:
	virtual bool KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress) override;
	virtual bool Click(int x, int y, MouseButton button, int clicks) override;


private:
	void ApplySwizzle(int swizzleIndex, bool wholeFleet);
	void ResetDefault();


private:
	struct HitZone {
		Rectangle rect;
		int swizzleIndex = -1;
		int action = 0; // 0 = select swatch, 1 = apply ship, 2 = apply fleet, 3 = reset, 4 = close
	};

	PlayerInfo &player;
	std::shared_ptr<Ship> targetShip;
	int selectedSwizzle = 0;
	std::string statusMessage;
	std::vector<HitZone> zones;
};

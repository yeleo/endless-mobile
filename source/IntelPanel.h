/* IntelPanel.h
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

#include <string>
#include <vector>

class PlayerInfo;



// "Deep Space Intel Station" panel listing major storyline & alien
// faction triggers with live condition status and one-click star-map jump.
class IntelPanel : public Panel {
public:
	explicit IntelPanel(PlayerInfo &player);

	virtual void Draw() override;


protected:
	virtual bool KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress) override;
	virtual bool Click(int x, int y, MouseButton button, int clicks) override;
	virtual bool Drag(double dx, double dy) override;
	virtual bool Scroll(double dx, double dy) override;


private:
	struct GuideEntry {
		std::string title;
		std::string systemName;
		std::string unlockCondition;
		std::string progressCondition;
		std::string clue;
	};

	struct HitZone {
		Rectangle rect;
		std::string systemName;
		int selectIndex = -1;
		bool isClose = false;
	};

	void LoadGuides();
	void LocateSystem(const std::string &systemName);


private:
	PlayerInfo &player;
	std::vector<GuideEntry> guides;
	std::vector<HitZone> zones;
	size_t selectedIndex = 0;
	double scroll = 0.;
};

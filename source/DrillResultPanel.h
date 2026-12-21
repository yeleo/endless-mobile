/* DrillResultPanel.h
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
#include "ShareCodec.h"

#include <cstdint>
#include <string>

class PlayerInfo;
class UI;



struct DrillResult {
	SharePayload payload;
	uint32_t elapsedTenths = 0;
	int defeated = 0;
	int total = 0;
	bool victory = false;
	bool fromInvite = false;
	uint32_t targetTimeTenths = 0; // 0 if no prior speedrun record
};

// Native dark-starship styled result panel for the memory-isolated Tactical Drill.
class DrillResultPanel : public Panel {
public:
	DrillResultPanel(PlayerInfo &realPlayer, UI &gamePanels, DrillResult result);

	virtual void Draw() override;
	virtual void Step() override;


protected:
	virtual bool KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress) override;
	virtual bool Click(int x, int y, MouseButton button, int clicks) override;


private:
	void OnShare();
	void OnSavePoster();
	void OnRetry();
	void OnExit();


private:
	PlayerInfo &realPlayer;
	UI &gamePanels;
	DrillResult result;
	std::string statusText;
};

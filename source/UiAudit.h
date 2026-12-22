/* UiAudit.h
Copyright (c) 2026 by Endless Sky contributors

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

#include "Rectangle.h"

#include <functional>
#include <string>

class Color;
class Panel;
class UI;



// On-demand geometric UI audit exporter (zero runtime overhead when inactive).
// Exposed to JS/Playwright as Module._esDumpUiAudit().
class UiAudit {
public:
	static bool Active() noexcept;
	static void SetActiveUIGetter(std::function<UI *()> getter);
	static void SetCurrentPanel(const std::string &panelName);

	static void RecordButton(const std::string &label, const Rectangle &boxRect,
		bool hasText, const Rectangle &textRect, bool enabled, const std::string &colorRole,
		const std::string &source = "interface");
	static void RecordCard(const std::string &id, const Rectangle &rect);
	static void RecordInput(const std::string &id, const Rectangle &rect, const std::string &value);

	static std::string ColorRole(const Color *color);
	static std::string PanelName(const Panel *panel);
	static const char *DumpCurrent();
};

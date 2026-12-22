/* PlatformTextInput.h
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

#ifdef __EMSCRIPTEN__

#include <cstdint>
#include <string>

namespace PlatformTextInput {
	// Custom SDL event ID pushed when the Web/Minigame text overlay submits text.
	uint32_t EventID();

	// Open the platform text input overlay (HTML <input> on Web, wx/tt.showKeyboard on Minigame).
	// inputMode: "text" (default), "numeric", or "decimal".
	void Open(const std::string &title, const std::string &initialText, int maxBytes = 0,
		bool submitOnConfirm = true, const char *inputMode = "text");

	// Pop the next submitted UTF-8 text and auto-submit flag from the queue.
	bool PopText(std::string &out, bool &autoSubmit);
}

#endif

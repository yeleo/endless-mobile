/* AndroidTextInput.h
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

#ifdef __ANDROID__

#include <cstdint>
#include <string>

namespace AndroidTextInput {
	// Custom SDL event ID pushed when the native Android text dialog submits text.
	uint32_t EventID();

	// Open the native Android top-aligned text input dialog via JNI.
	void Open(const std::string &title, const std::string &initialText, int maxBytes = 0);

	// Pop the next submitted UTF-8 text from the thread-safe queue.
	bool PopText(std::string &out);
}

#endif

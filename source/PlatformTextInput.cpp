/* PlatformTextInput.cpp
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

#ifdef __EMSCRIPTEN__

#include "PlatformTextInput.h"

#include <SDL2/SDL.h>
#include <emscripten.h>

#include <mutex>
#include <queue>
#include <utility>

namespace {
	struct PendingText {
		std::string text;
		bool autoSubmit = false;
	};

	std::mutex queueMutex;
	std::queue<PendingText> pendingQueue;
	uint32_t customEventId = 0;
}

uint32_t PlatformTextInput::EventID()
{
	if(customEventId == 0)
		customEventId = SDL_RegisterEvents(1);
	return customEventId;
}

void PlatformTextInput::Open(const std::string &title, const std::string &initialText,
	int maxBytes, bool submitOnConfirm, const char *inputMode)
{
	EM_ASM({
		var titleStr = UTF8ToString($0);
		var initStr = UTF8ToString($1);
		var maxB = $2;
		var submitFlag = $3;
		var modeStr = UTF8ToString($4);
		var g = (typeof globalThis !== 'undefined') ? globalThis
			: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
		if (g && typeof g.__esOpenTextInput === 'function') {
			g.__esOpenTextInput(titleStr, initStr, maxB, submitFlag, modeStr);
		}
	}, title.c_str(), initialText.c_str(), maxBytes, submitOnConfirm ? 1 : 0, inputMode ? inputMode : "text");
}

bool PlatformTextInput::PopText(std::string &out, bool &autoSubmit)
{
	std::lock_guard<std::mutex> lock(queueMutex);
	if(pendingQueue.empty())
		return false;
	out = std::move(pendingQueue.front().text);
	autoSubmit = pendingQueue.front().autoSubmit;
	pendingQueue.pop();
	return true;
}

extern "C" EMSCRIPTEN_KEEPALIVE void esOnPlatformTextInput(const char *utf8Text, int autoSubmit)
{
	if(!utf8Text)
		return;
	{
		std::lock_guard<std::mutex> lock(queueMutex);
		pendingQueue.push({std::string(utf8Text), autoSubmit != 0});
	}
	SDL_Event event{};
	event.type = PlatformTextInput::EventID();
	SDL_PushEvent(&event);
}

#endif

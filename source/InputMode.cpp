/* InputMode.cpp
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

#include "InputMode.h"

#include "CustomEvents.h"
#include "GamePad.h"

#ifdef ES_USE_SDL3
#include <SDL3/SDL_timer.h>
#else
#include <SDL2/SDL_timer.h>
#endif

#ifdef __EMSCRIPTEN__
#include <emscripten.h>
#endif

#include <cstdlib>

namespace {
	constexpr Uint32 SWITCH_DEBOUNCE_MS = 200;

	InputMode currentMode = InputMode::KEYBOARD_MOUSE;
	bool initialized = false;
	bool isMinigameSandbox = false;
	bool forceTouchUrlParam = false;
	bool sawNativeTouch = false;
	Uint32 lastSwitchTicks = 0;
	bool hasSwitched = false;

	bool DetectMinigameSandbox()
	{
#ifdef ES_MINIGAME
		return true;
#elif defined(__EMSCRIPTEN__)
		return EM_ASM_INT({
			var g = (typeof globalThis !== 'undefined') ? globalThis
				: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
			if (!g) return 0;
			return (typeof g.wx !== 'undefined' || typeof g.tt !== 'undefined') ? 1 : 0;
		}) != 0;
#else
		return false;
#endif
	}

	bool DetectForceTouchParam()
	{
#ifdef __EMSCRIPTEN__
		return EM_ASM_INT({
			var g = (typeof globalThis !== 'undefined') ? globalThis
				: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
			if (!g || !g.location || typeof g.location.search !== 'string') return 0;
			return /[?&]touch=1(?:&|$)/.test(g.location.search) ? 1 : 0;
		}) != 0;
#else
		return false;
#endif
	}

	bool DetectCoarseOnlyPointer()
	{
#ifdef __EMSCRIPTEN__
		return EM_ASM_INT({
			var g = (typeof globalThis !== 'undefined') ? globalThis
				: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
			if (!g || typeof g.matchMedia !== 'function') return 0;
			var coarse = g.matchMedia('(pointer: coarse)').matches;
			var fine = g.matchMedia('(any-pointer: fine)').matches;
			return (coarse && !fine) ? 1 : 0;
		}) != 0;
#else
		return false;
#endif
	}
}



void InputMode::Init()
{
	if(initialized)
		return;
	initialized = true;
	isMinigameSandbox = DetectMinigameSandbox();
	forceTouchUrlParam = DetectForceTouchParam();
	sawNativeTouch = false;
	hasSwitched = false;
	lastSwitchTicks = 0;

#if defined(ES_MINIGAME) || defined(__ANDROID__)
	currentMode = TOUCH;
#elif defined(__EMSCRIPTEN__)
	if(isMinigameSandbox || forceTouchUrlParam || DetectCoarseOnlyPointer())
		currentMode = TOUCH;
	else
		currentMode = KEYBOARD_MOUSE;
#else
	currentMode = KEYBOARD_MOUSE;
#endif
}



InputMode InputMode::Current()
{
	if(!initialized)
		Init();
	return currentMode;
}



void InputMode::Set(InputMode mode)
{
	if(!initialized)
		Init();
	if(currentMode == mode)
		return;
	currentMode = mode;
	lastSwitchTicks = SDL_GetTicks();
	hasSwitched = true;
	CustomEvents::SendAdjustText();
}



const char *InputMode::Suffix()
{
	switch(Current())
	{
		case TOUCH:
			return ":touch";
		case GAMEPAD:
			return ":gamepad";
		case KEYBOARD_MOUSE:
		default:
			return "";
	}
}



bool InputMode::IsTouch()
{
	return Current() == TOUCH;
}



bool InputMode::IsGamepad()
{
	return Current() == GAMEPAD;
}



bool InputMode::IsMinigameSandbox()
{
	if(!initialized)
		Init();
	return isMinigameSandbox;
}



bool InputMode::ShouldSimulateTouch()
{
	if(!initialized)
		Init();
	return forceTouchUrlParam || (isMinigameSandbox && !sawNativeTouch);
}



bool InputMode::HandleEvent(const SDL_Event &event)
{
	if(!initialized)
		Init();

	InputMode candidate = currentMode;
	bool detected = false;

	switch(event.type)
	{
		case SDL_FINGERDOWN:
		case SDL_FINGERMOTION:
			sawNativeTouch = true;
			candidate = TOUCH;
			detected = true;
			break;

		case SDL_KEYDOWN:
		{
#ifdef ES_USE_SDL3
			SDL_Keycode sym = event.key.key;
#else
			SDL_Keycode sym = event.key.keysym.sym;
#endif
			if(!forceTouchUrlParam && !isMinigameSandbox && sym != SDLK_AC_BACK)
			{
				candidate = KEYBOARD_MOUSE;
				detected = true;
			}
			break;
		}

		case SDL_MOUSEWHEEL:
			if(event.wheel.which != SDL_TOUCH_MOUSEID && !forceTouchUrlParam && !isMinigameSandbox)
			{
				candidate = KEYBOARD_MOUSE;
				detected = true;
			}
			break;

		case SDL_MOUSEBUTTONDOWN:
			if(event.button.which != SDL_TOUCH_MOUSEID && !forceTouchUrlParam && !isMinigameSandbox)
			{
				candidate = KEYBOARD_MOUSE;
				detected = true;
			}
			break;

		case SDL_MOUSEMOTION:
			if(event.motion.which != SDL_TOUCH_MOUSEID && !forceTouchUrlParam && !isMinigameSandbox
				&& (std::abs(event.motion.xrel) + std::abs(event.motion.yrel)) >= 4)
			{
				candidate = KEYBOARD_MOUSE;
				detected = true;
			}
			break;

		case SDL_CONTROLLERBUTTONDOWN:
			candidate = GAMEPAD;
			detected = true;
			break;

		case SDL_CONTROLLERAXISMOTION:
			if(std::abs(static_cast<int>(event.caxis.value)) > GamePad::DeadZone() * 2)
			{
				candidate = GAMEPAD;
				detected = true;
			}
			break;

		default:
			break;
	}

	if(!detected || candidate == currentMode)
		return false;

	Uint32 now = SDL_GetTicks();
	if(hasSwitched && (now - lastSwitchTicks) < SWITCH_DEBOUNCE_MS)
		return false;

	Set(candidate);
	return true;
}

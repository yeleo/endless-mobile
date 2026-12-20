/* InputMode.h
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

#include <cstdint>

#ifdef ES_USE_SDL3
#include <SDL3/SDL_events.h>
#else
#include <SDL2/SDL_events.h>
#endif



// Host-level three-state input mode tracker (Keyboard/Mouse, Touch, Gamepad).
// Supports seamless runtime hot-switching with debounce so UI hints, shortcut
// tags, tooltips, help text, and preferences automatically adapt to the active device.
class InputMode {
public:
	enum Value : uint8_t {
		KEYBOARD_MOUSE,
		TOUCH,
		GAMEPAD
	};

	constexpr InputMode() = default;
	constexpr InputMode(Value v) : value(v) {}
	constexpr operator Value() const { return value; }
	explicit operator bool() const = delete;

	static void Init();
	static InputMode Current();
	static void Set(InputMode mode);

	// Returns "", ":touch", or ":gamepad" for variant lookup.
	static const char *Suffix();
	static bool IsTouch();
	static bool IsGamepad();

	// True when running inside a minigame sandbox (compile-time ES_MINIGAME
	// or runtime presence of wx / tt globals).
	static bool IsMinigameSandbox();

	// True when mouse events should be translated into synthetic touch events
	// (only in minigame sandbox before any real touch event, or when ?touch=1).
	static bool ShouldSimulateTouch();

	// Inspect a raw SDL event (before any touch simulation) and switch mode
	// with a 200ms debounce window. Broadcasts CustomEvents::SendAdjustText()
	// whenever the active mode changes. Returns true if the mode changed.
	static bool HandleEvent(const SDL_Event &event);

private:
	Value value = KEYBOARD_MOUSE;
};

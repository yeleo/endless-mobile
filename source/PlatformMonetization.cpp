/* PlatformMonetization.cpp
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

#include "PlatformMonetization.h"

#ifdef __EMSCRIPTEN__
#include <emscripten.h>

extern "C" EMSCRIPTEN_KEEPALIVE void esOnRewardedAdResult(void *cbPtr, int ok)
{
	if(!cbPtr)
		return;
	auto *fn = static_cast<std::function<void(bool)> *>(cbPtr);
	if(*fn)
		(*fn)(ok != 0);
	delete fn;
}
#endif



namespace PlatformMonetization
{
	bool IsAvailable()
	{
#ifdef __EMSCRIPTEN__
		return EM_ASM_INT({
			var g = (typeof globalThis !== 'undefined') ? globalThis
				: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
			return (g && g.__esMinigameBridge && g.__esMinigameBridge.isAdAvailable()) ? 1 : 0;
		}) != 0;
#else
		return false;
#endif
	}



	void ShowRewardedAd(AdSlot slot, std::function<void(bool)> callback)
	{
#ifdef __EMSCRIPTEN__
		auto *cbPtr = callback ? new std::function<void(bool)>(std::move(callback)) : nullptr;
		EM_ASM({
			var slotId = $0;
			var cb = $1;
			var g = (typeof globalThis !== 'undefined') ? globalThis
				: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
			if (g && g.__esMinigameBridge) {
				g.__esMinigameBridge.showRewardedAd(slotId, function(ok) {
					if (cb) {
						var mod = (typeof Module !== 'undefined') ? Module : (g ? g.Module : null);
						if (mod && mod._esOnRewardedAdResult) {
							mod._esOnRewardedAdResult(cb, ok ? 1 : 0);
						}
					}
				});
			} else if (cb) {
				var mod = (typeof Module !== 'undefined') ? Module : (g ? g.Module : null);
				if (mod && mod._esOnRewardedAdResult) {
					mod._esOnRewardedAdResult(cb, 0);
				}
			}
		}, static_cast<int>(slot), cbPtr);
		if(!cbPtr)
			return;
#else
		(void)slot;
		if(callback)
			callback(false);
#endif
	}
}

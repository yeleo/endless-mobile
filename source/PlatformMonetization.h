/* PlatformMonetization.h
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

#include <functional>



// Thin platform abstraction for optional rewarded-ad placements.
namespace PlatformMonetization
{
	enum class AdSlot
	{
		PLATINUM_RESCUE,
		SALVAGE_TUG,
		VIP_CONTRACT,
		BANK_MORATORIUM,
		DIPLOMATIC_IMMUNITY,
		HYPER_LOGISTICS,
		QUANTUM_CLOUD_SYNC
	};

	bool IsAvailable();
	void ShowRewardedAd(AdSlot slot, std::function<void(bool)> callback);
}

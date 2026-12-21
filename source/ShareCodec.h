/* ShareCodec.h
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

#include <cstdint>
#include <string>

struct SharePayload {
	int version = 1;
	std::string mode = "trial"; // "trial" or "speedrun"
	std::string shipName = "Sparrow";
	int swizzle = 0;
	uint32_t seed = 0;
	uint32_t timeTenths = 0; // 0.1s units, 0 = pure trial
	std::string captainName; // up to 18 UTF-8 bytes
	std::string giftId; // one-way newbie supply voucher ID
};

// Pure-frontend compact URL-safe share codec (< 120 bytes) and invite state.
// Strictly compliant: NO rewards are ever granted to the sharer.
class ShareCodec {
public:
	static std::string Encode(const SharePayload &payload);
	static bool Decode(const std::string &token, SharePayload &out);

	static std::string BuildShareTitle(const SharePayload &payload);
	static std::string FormatTenths(uint32_t tenths);
	static std::string GenerateGiftId(uint32_t seed);
	static void ShareChallenge(const SharePayload &payload);

	// Pending invite received at launch or wx.onShow.
	static void SetPendingInvite(const SharePayload &payload);
	static bool HasPendingInvite();
	static const SharePayload &PeekPendingInvite();
	static SharePayload ConsumePendingInvite();
	static void ClearPendingInvite();

	// One-way newbie supply voucher waiting to be credited once on first landing.
	static void SetPendingGiftClaim(const std::string &giftId);
	static bool HasPendingGiftClaim();
	static std::string ConsumePendingGiftClaim();
};

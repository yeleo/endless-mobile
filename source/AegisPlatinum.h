/* AegisPlatinum.h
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

#include "PlatformMonetization.h"

#include <functional>
#include <string>

class PlayerInfo;
class UI;



// Unified "Aegis Platinum" (星穹白金特勤) scheduling, daily quota management,
// and in-universe radio dispatch confirmation/receipt layer.
namespace AegisPlatinum
{
	// Daily quota constants.
	constexpr int VIP_DAILY_LIMIT = 5;
	constexpr int MORATORIUM_DAILY_LIMIT = 1;
	constexpr int MORATORIUM_DURATION_DAYS = 15;

	// Current local/UTC calendar date encoded as YYYYMMDD.
	int CurrentDayKey();

	// Daily quota helpers persisted in PlayerInfo::Conditions() (upstream-safe).
	int DailyUsed(const PlayerInfo &player, const std::string &condPrefix);
	int DailyRemaining(const PlayerInfo &player, const std::string &condPrefix, int limit);
	bool CanUseDaily(const PlayerInfo &player, const std::string &condPrefix, int limit);
	void ConsumeDaily(PlayerInfo &player, const std::string &condPrefix);

	// Debt moratorium helpers ("aegis: moratorium days").
	int MoratoriumDays(const PlayerInfo &player);
	void ActivateMoratorium(PlayerInfo &player, int days = MORATORIUM_DURATION_DAYS);
	int ConsumeMoratoriumDay(PlayerInfo &player);

	// Present a themed Aegis Platinum confirmation dialog, invoke rewarded-ad
	// sponsorship on confirmation, run onGranted() + Files::SyncSaves() on
	// success, and display an in-universe radio receipt.
	void RequestService(UI &ui, PlatformMonetization::AdSlot slot,
		const std::string &briefing, const std::string &receipt,
		std::function<void()> onGranted);

	// VIP_CONTRACT: Generate 1-2 capacity-matched, high-payout express jobs
	// prioritized toward active mission destinations (2-5 jumps).
	int DispatchVipContracts(PlayerInfo &player, std::string &outSummary);

	// PLATINUM_RESCUE: Restore flagship hull/shields and optionally tow to
	// nearest friendly landable planet or deliver emergency fuel.
	bool ExecutePlatinumRescue(PlayerInfo &player, bool towToNearestPlanet,
		std::string &outReceipt);
	bool ExecuteEmergencyRefuel(PlayerInfo &player, std::string &outReceipt);
}

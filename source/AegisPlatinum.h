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
#include <memory>
#include <string>

class Panel;
class Planet;
class PlayerInfo;
class Ship;
class System;
class UI;



// Unified "Aegis Platinum" (星穹白金特勤) scheduling, daily quota management,
// and in-universe radio dispatch confirmation/receipt layer.
namespace AegisPlatinum
{
	// Daily quota constants.
	constexpr int VIP_DAILY_LIMIT = 5;
	constexpr int MORATORIUM_DAILY_LIMIT = 1;
	constexpr int MORATORIUM_DURATION_DAYS = 15;
	constexpr int SALVAGE_TUG_DAILY_LIMIT = 5;
	constexpr int DIPLOMATIC_DAILY_LIMIT = 3;
	constexpr int HYPER_LOGISTICS_DAILY_LIMIT = 5;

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
	// Uses a global non-interruptible modal lock (AdPendingPanel) while the ad
	// is in flight to block input and freeze underlying simulation/audio.
	void RequestService(UI &ui, PlatformMonetization::AdSlot slot,
		const std::string &briefing, const std::string &receipt,
		std::function<void()> onGranted);

	// Helper: obtain a weak_ptr to a Panel currently on ui.Stack().
	std::weak_ptr<Panel> FindWeakPanel(const UI &ui, const Panel *self);

	// VIP_CONTRACT: Generate 1-2 capacity-matched, high-payout express jobs
	// prioritized toward active mission destinations (2-5 jumps).
	int DispatchVipContracts(PlayerInfo &player, std::string &outSummary);

	// PLATINUM_RESCUE: Restore flagship hull/shields and optionally tow to
	// nearest friendly landable planet or deliver emergency fuel.
	bool ExecutePlatinumRescue(PlayerInfo &player, bool towToNearestPlanet,
		std::string &outReceipt);
	bool ExecuteEmergencyRefuel(PlayerInfo &player, std::string &outReceipt);

	// Shared friendly port lookup (falls back to player's last docked planet).
	const Planet *FindNearestFriendlyPort(const PlayerInfo &player, const System *origin);

	// SALVAGE_TUG: Briefing/receipt builders and ship tow execution.
	std::string SalvageLootBriefing(const PlayerInfo &player, const std::string &itemLabel,
		const Planet *dest);
	std::string SalvageLootReceipt(const PlayerInfo &player, const std::string &itemLabel,
		int count, const Planet *dest);
	std::string SalvageShipBriefing(const PlayerInfo &player, const std::string &shipLabel,
		const Planet *dest);
	bool ExecuteSalvageShipTow(PlayerInfo &player, const std::shared_ptr<Ship> &ship,
		const Planet *dest, std::string &outReceipt);

	// DIPLOMATIC_IMMUNITY: Briefing/receipt builders.
	std::string DiplomaticBriefing(const PlayerInfo &player, bool isPlanet,
		const std::string &targetLabel);
	std::string DiplomaticReceipt(const PlayerInfo &player, bool isPlanet,
		const std::string &targetLabel);

	// HYPER_LOGISTICS: Check for remote parked ships / remote planetary storage
	// and execute instant relocation to player's current docked planet.
	bool HasRemoteAssets(const PlayerInfo &player, const Ship *selectedShip);
	std::string HyperLogisticsBriefing(const PlayerInfo &player, const Ship *selectedShip);
	int ExecuteHyperLogistics(PlayerInfo &player, Ship *selectedShip, std::string &outReceipt);
}

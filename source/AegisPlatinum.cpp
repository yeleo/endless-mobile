/* AegisPlatinum.cpp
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

#include "AegisPlatinum.h"

#include "CargoHold.h"
#include "ConditionsStore.h"
#include "DataFile.h"
#include "DialogPanel.h"
#include "DistanceMap.h"
#include "Files.h"
#include "Government.h"
#include "Mission.h"
#include "Planet.h"
#include "PlayerInfo.h"
#include "Random.h"
#include "Ship.h"
#include "System.h"
#include "UI.h"
#include "text/DisplayLabel.h"
#include "text/Format.h"

#include <algorithm>
#include <cmath>
#include <ctime>
#include <set>
#include <sstream>
#include <vector>

using namespace std;

namespace {
	string EscapeDataString(const string &input)
	{
		string out;
		out.reserve(input.size());
		for(char c : input)
		{
			if(c == '"' || c == '\n' || c == '\r')
				out.push_back(' ');
			else
				out.push_back(c);
		}
		return out;
	}

	string FriendlyPlanetLabel(const Planet *planet)
	{
		if(!planet)
			return "未知星港";
		return CjkDisplay::ObjectLabel("planet", planet->DisplayName());
	}

	string FriendlySystemLabel(const System *system)
	{
		if(!system)
			return "未知星系";
		return CjkDisplay::ObjectLabel("system", system->DisplayName());
	}

	const Planet *FindNearestFriendlyPlanet(const PlayerInfo &player, const System *origin)
	{
		if(!origin)
			return nullptr;

		// Prefer a friendly landable planet inside the current system first.
		for(const StellarObject &obj : origin->Objects())
		{
			const Planet *p = obj.GetPlanet();
			if(p && p->IsAccessible(player.Flagship()) && p->CanLand() && !p->IsWormhole())
			{
				const Government *gov = p->GetGovernment();
				if(!gov || !gov->IsEnemy())
					return p;
			}
		}

		// Otherwise expand via DistanceMap up to 6 jumps.
		DistanceMap map(origin, 6);
		int bestDist = 999;
		const Planet *best = nullptr;
		for(const System *sys : map.Systems())
		{
			int d = map.Days(*sys);
			if(d <= 0 || d >= bestDist)
				continue;
			for(const StellarObject &obj : sys->Objects())
			{
				const Planet *p = obj.GetPlanet();
				if(p && p->IsAccessible(player.Flagship()) && p->CanLand() && !p->IsWormhole())
				{
					const Government *gov = p->GetGovernment();
					if(!gov || !gov->IsEnemy())
					{
						best = p;
						bestDist = d;
						break;
					}
				}
			}
		}
		return best;
	}

	void BuildVipCandidates(const PlayerInfo &player, vector<pair<const Planet *, int>> &outPreferred,
		vector<pair<const Planet *, int>> &outNearby)
	{
		const System *origin = player.GetSystem();
		const Planet *currentPlanet = player.GetPlanet();
		if(!origin)
			return;

		set<const System *> activeDestSystems;
		for(const Mission &m : player.Missions())
		{
			if(m.IsVisible() && m.Destination() && m.Destination()->GetSystem())
				activeDestSystems.insert(m.Destination()->GetSystem());
		}

		DistanceMap map(origin, 6);
		for(const System *sys : map.Systems())
		{
			if(!sys || sys == origin)
				continue;
			int jumps = map.Days(*sys);
			if(jumps < 1 || jumps > 6)
				continue;

			for(const StellarObject &obj : sys->Objects())
			{
				const Planet *p = obj.GetPlanet();
				if(!p || p == currentPlanet || p->IsWormhole() || !p->CanLand())
					continue;
				if(!p->GetPort().HasService(Port::ServicesType::JobBoard))
					continue;
				const Government *gov = p->GetGovernment();
				if(gov && gov->IsEnemy())
					continue;

				if(activeDestSystems.contains(sys))
					outPreferred.emplace_back(p, jumps);
				else if(jumps >= 2 && jumps <= 5)
					outNearby.emplace_back(p, jumps);
			}
		}

		// Fall back to any 1-jump port if the sector is sparse.
		if(outPreferred.empty() && outNearby.empty())
		{
			for(const System *sys : map.Systems())
			{
				if(!sys || sys == origin)
					continue;
				int jumps = map.Days(*sys);
				for(const StellarObject &obj : sys->Objects())
				{
					const Planet *p = obj.GetPlanet();
					if(!p || p == currentPlanet || p->IsWormhole() || !p->CanLand())
						continue;
					const Government *gov = p->GetGovernment();
					if(!gov || !gov->IsEnemy())
						outNearby.emplace_back(p, max(1, jumps));
				}
			}
		}
	}

	bool CreateVipJob(PlayerInfo &player, const Planet *dest, int jumps, bool isCargo, int amount, int64_t payout,
		const string &labelTag)
	{
		if(!dest || !dest->GetSystem() || amount <= 0 || payout <= 0)
			return false;

		string planetLabel = EscapeDataString(FriendlyPlanetLabel(dest));
		string sysLabel = EscapeDataString(FriendlySystemLabel(dest->GetSystem()));
		string destTrueName = dest->TrueName();
		int deadlineDays = max(12, jumps * 4 + 8);
		string payStr = Format::CreditString(payout, false);

		ostringstream oss;
		oss << "mission \"Aegis VIP " << labelTag << "\"\n";
		oss << "\tjob\n";
		if(isCargo)
		{
			oss << "\tname \"【白金专单】特快加密货运（" << amount << "吨）\"\n";
			oss << "\tdescription \"星穹白金特勤定向匹配：将 " << amount << " 吨高密级精密元件直运至"
				<< planetLabel << "（" << sysLabel << "，约 " << jumps << " 跳）。报酬已含 1.65 倍加急津贴。\"\n";
			oss << "\tcargo \"精密元件\" " << amount << "\n";
		}
		else
		{
			oss << "\tname \"【白金专单】贵宾加密护送（" << amount << "人）\"\n";
			oss << "\tdescription \"星穹白金特勤定向匹配：护送 " << amount << " 名星网财团密使前往"
				<< planetLabel << "（" << sysLabel << "，约 " << jumps << " 跳）。报酬已含 1.7 倍专机津贴。\"\n";
			oss << "\tpassengers " << amount << "\n";
		}
		oss << "\tdestination \"" << destTrueName << "\"\n";
		oss << "\tdeadline " << deadlineDays << "\n";
		oss << "\ton complete\n";
		oss << "\t\tpayment " << payout << "\n";
		oss << "\t\tdialog \"密使暗号核验通过，白金加急结算款 " << payStr << " 已即时汇入您的账户。\"\n";

		istringstream in(oss.str());
		DataFile data(in);
		auto it = data.begin();
		if(it == data.end())
			return false;

		Mission job(*it, &player.Conditions(), &player.VisitedSystems(), &player.VisitedPlanets());
		if(!job.IsValid() || !job.Destination())
			return false;
		job.CalculateJumps(player.GetSystem());
		player.PrependAvailableJob(std::move(job));
		return true;
	}
}



namespace AegisPlatinum
{
	int CurrentDayKey()
	{
		time_t now = time(nullptr);
		struct tm *t = localtime(&now);
		if(!t)
			return 20260101;
		return (t->tm_year + 1900) * 10000 + (t->tm_mon + 1) * 100 + t->tm_mday;
	}



	int DailyUsed(const PlayerInfo &player, const string &condPrefix)
	{
		const auto &conds = player.Conditions();
		int64_t storedDay = conds.Get(condPrefix + " day");
		if(storedDay != CurrentDayKey())
			return 0;
		return static_cast<int>(max<int64_t>(0, conds.Get(condPrefix + " count")));
	}



	int DailyRemaining(const PlayerInfo &player, const string &condPrefix, int limit)
	{
		return max(0, limit - DailyUsed(player, condPrefix));
	}



	bool CanUseDaily(const PlayerInfo &player, const string &condPrefix, int limit)
	{
		return DailyRemaining(player, condPrefix, limit) > 0;
	}



	void ConsumeDaily(PlayerInfo &player, const string &condPrefix)
	{
		auto &conds = player.Conditions();
		int today = CurrentDayKey();
		if(conds.Get(condPrefix + " day") != today)
		{
			conds[condPrefix + " day"] = today;
			conds[condPrefix + " count"] = 1;
		}
		else
			conds[condPrefix + " count"] = max<int64_t>(0, conds.Get(condPrefix + " count")) + 1;
	}



	int MoratoriumDays(const PlayerInfo &player)
	{
		return static_cast<int>(max<int64_t>(0, player.Conditions().Get("aegis: moratorium days")));
	}



	void ActivateMoratorium(PlayerInfo &player, int days)
	{
		auto &conds = player.Conditions();
		int64_t cur = max<int64_t>(0, conds.Get("aegis: moratorium days"));
		conds["aegis: moratorium days"] = max<int64_t>(cur, days);
		ConsumeDaily(player, "aegis: moratorium");
	}



	int ConsumeMoratoriumDay(PlayerInfo &player)
	{
		auto &conds = player.Conditions();
		int64_t cur = conds.Get("aegis: moratorium days");
		if(cur <= 0)
			return 0;
		--cur;
		conds["aegis: moratorium days"] = cur;
		return static_cast<int>(cur);
	}



	void RequestService(UI &ui, PlatformMonetization::AdSlot slot,
		const string &briefing, const string &receipt,
		function<void()> onGranted)
	{
		UI *uiPtr = &ui;
		ui.Push(DialogPanel::CallFunctionIfOk([uiPtr, slot, receipt, onGranted = std::move(onGranted)]() mutable {
			PlatformMonetization::ShowRewardedAd(slot, [uiPtr, receipt, onGranted = std::move(onGranted)](bool ok) mutable {
				if(!ok)
				{
					uiPtr->Push(DialogPanel::Info("【星穹白金特勤】\n星网赞助信道中断，本次特勤调度已取消。"));
					return;
				}
				if(onGranted)
					onGranted();
				Files::SyncSaves();
				if(!receipt.empty())
					uiPtr->Push(DialogPanel::Info(receipt));
			});
		}, briefing, 1));
	}



	int DispatchVipContracts(PlayerInfo &player, string &outSummary)
	{
		vector<pair<const Planet *, int>> preferred;
		vector<pair<const Planet *, int>> nearby;
		BuildVipCandidates(player, preferred, nearby);

		auto pickTarget = [&](size_t idx) -> pair<const Planet *, int> {
			if(!preferred.empty())
				return preferred[idx % preferred.size()];
			if(!nearby.empty())
				return nearby[idx % nearby.size()];
			return {nullptr, 0};
		};

		int freeCargo = max(0, player.Cargo().Free());
		int freeBunks = max(0, player.Cargo().BunksFree());
		int created = 0;
		ostringstream summary;
		summary << "【白金密使暗号核验通过】\n";

		bool hasAny = !preferred.empty() || !nearby.empty();
		if(!hasAny)
		{
			outSummary = "【白金密使暗号核验通过】\n当前星域周边暂无友好直航星港，请跃迁至星网覆盖区后重试。";
			return 0;
		}

		// Generate cargo contract tailored to 70%-100% of remaining cargo capacity.
		if(freeCargo >= 10)
		{
			auto [dest, jumps] = pickTarget(Random::Int(max<size_t>(1, preferred.empty() ? nearby.size() : preferred.size())));
			double fillRatio = 0.72 + 0.25 * (Random::Int(100) / 100.);
			int tons = max(5, static_cast<int>(floor(freeCargo * fillRatio)));
			double mult = 1.55 + 0.25 * (Random::Int(100) / 100.);
			int64_t payout = static_cast<int64_t>(round((tons * (1600 + 850 * jumps) + 12000 * jumps) * mult));
			payout = (payout / 100) * 100;
			if(CreateVipJob(player, dest, jumps, true, tons, payout, "C" + to_string(Random::Int(9999))))
			{
				++created;
				summary << "• 已置顶加密货运：" << tons << " 吨 → " << FriendlyPlanetLabel(dest)
					<< "（" << Format::CreditString(payout) << "）\n";
			}
		}

		// Generate VIP passenger contract tailored to 70%-100% of remaining bunks.
		if(freeBunks >= 2)
		{
			auto [dest, jumps] = pickTarget(Random::Int(max<size_t>(1, preferred.empty() ? nearby.size() : preferred.size())) + 1);
			double fillRatio = 0.75 + 0.25 * (Random::Int(100) / 100.);
			int count = max(1, static_cast<int>(floor(freeBunks * fillRatio)));
			double mult = 1.55 + 0.25 * (Random::Int(100) / 100.);
			int64_t payout = static_cast<int64_t>(round((count * (3200 + 1800 * jumps) + 15000 * jumps) * mult));
			payout = (payout / 100) * 100;
			if(CreateVipJob(player, dest, jumps, false, count, payout, "P" + to_string(Random::Int(9999))))
			{
				++created;
				summary << "• 已置顶贵宾护送：" << count << " 人 → " << FriendlyPlanetLabel(dest)
					<< "（" << Format::CreditString(payout) << "）\n";
			}
		}

		// Fallback if both cargo and bunks are tiny (starter ship or full hold).
		if(created == 0)
		{
			auto [dest, jumps] = pickTarget(0);
			int tons = max(5, freeCargo);
			int64_t payout = static_cast<int64_t>((18000 + 12000 * jumps) * 1.65);
			if(CreateVipJob(player, dest, jumps, true, tons, payout, "E" + to_string(Random::Int(9999))))
			{
				++created;
				summary << "• 已置顶加急密函：" << tons << " 吨 → " << FriendlyPlanetLabel(dest)
					<< "（" << Format::CreditString(payout) << "）\n";
			}
		}

		ConsumeDaily(player, "aegis: vip");
		int rem = DailyRemaining(player, "aegis: vip", VIP_DAILY_LIMIT);
		summary << "今日剩余白金专单配额：" << rem << " / " << VIP_DAILY_LIMIT << "。";
		outSummary = summary.str();
		return created;
	}



	bool ExecutePlatinumRescue(PlayerInfo &player, bool towToNearestPlanet, string &outReceipt)
	{
		Ship *flagship = player.Flagship();
		if(!flagship)
			return false;

		double minFuel = max(flagship->JumpNavigation().JumpFuel(), 100.);
		flagship->ApplyPlatinumRescue(0.35, 0.35, minFuel);

		if(towToNearestPlanet)
		{
			const Planet *safePlanet = FindNearestFriendlyPlanet(player, player.GetSystem());
			if(safePlanet && safePlanet->GetSystem())
			{
				player.SetSystem(*safePlanet->GetSystem());
				player.SetPlanet(safePlanet);
				outReceipt = "【星穹创伤小组 · 脱离回执】\n武装突击艇已成功突破火线，将旗舰及全舱货物安全拖回 "
					+ FriendlyPlanetLabel(safePlanet) + "（" + FriendlySystemLabel(safePlanet->GetSystem())
					+ "）。船体应急修复完毕，请立即前往整备库检修。";
				return true;
			}
		}

		outReceipt = "【星穹创伤小组 · 抢修回执】\n维修无人机已完成紧急焊补与能源重启，旗舰动力恢复，应急燃料已补足。";
		return true;
	}



	bool ExecuteEmergencyRefuel(PlayerInfo &player, string &outReceipt)
	{
		Ship *flagship = player.Flagship();
		if(!flagship)
			return false;

		double minFuel = max(flagship->JumpNavigation().JumpFuel(), 100.);
		flagship->AddEmergencyFuel(minFuel);

		outReceipt = "【星穹白金特勤 · 空投回执】\n高速补给无人机已完成轨道交会，应急跃迁燃料已注入旗舰主罐。";
		return true;
	}
}

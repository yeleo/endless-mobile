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

#include "audio/Audio.h"
#include "CargoHold.h"
#include "Color.h"
#include "ConditionsStore.h"
#include "DataFile.h"
#include "Date.h"
#include "DialogPanel.h"
#include "DistanceMap.h"
#include "shader/FillShader.h"
#include "Files.h"
#include "GameData.h"
#include "Government.h"
#include "Mission.h"
#include "Panel.h"
#include "Planet.h"
#include "PlayerInfo.h"
#include "Random.h"
#include "Screen.h"
#include "Ship.h"
#include "ShipEvent.h"
#include "StartConditions.h"
#include "System.h"
#include "UI.h"
#include "text/Alignment.h"
#include "text/DisplayLabel.h"
#include "text/DisplayText.h"
#include "text/Font.h"
#include "text/FontSet.h"
#include "text/Format.h"
#include "text/Truncate.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <ctime>
#include <set>
#include <sstream>
#include <vector>

using namespace std;

namespace {
	bool g_adInFlight = false;

	// Non-interruptible modal panel pushed while a rewarded ad is in flight.
	// Pauses audio, blocks all input, freezes underlying panels & engine step,
	// and enforces a 60-second safety timeout in case the host SDK drops a callback.
	class AdPendingPanel : public Panel {
	public:
		AdPendingPanel()
			: startTime(chrono::steady_clock::now())
		{
			SetInterruptible(false);
			Audio::Pause();
		}

		~AdPendingPanel() override
		{
			Audio::Resume();
		}

		void Dismiss()
		{
			if(dismissed)
				return;
			dismissed = true;
			g_adInFlight = false;
			if(auto *ui = &GetUI())
				ui->Pop(this);
		}

		void Step() override
		{
			if(dismissed)
				return;
			auto elapsed = chrono::duration_cast<chrono::seconds>(
				chrono::steady_clock::now() - startTime).count();
			if(elapsed >= 60)
			{
				dismissed = true;
				g_adInFlight = false;
				UI &ui = GetUI();
				ui.Pop(this);
				ui.Push(DialogPanel::Info("【星穹白金特勤】\n星网赞助信道响应超时，本次特勤调度已自动取消。"));
			}
		}

		void Draw() override
		{
			const Color &backdrop = *GameData::Colors().Get("dialog backdrop");
			const Color &panelBg = *GameData::Colors().Get("panel background");
			const Color &outline = *GameData::Colors().Get("panel outline");
			const Color &bright = *GameData::Colors().Get("bright");
			const Color &medium = *GameData::Colors().Get("medium");

			FillShader::Fill(Point(0., 0.), Point(Screen::Width(), Screen::Height()), backdrop);
			const double boxW = min(460., Screen::Width() - 40.);
			const double boxH = 96.;
			Rectangle box(Point(0., 0.), Point(boxW, boxH));
			FillShader::Fill(box, panelBg);
			FillShader::Fill(Point(0., box.Top()), Point(boxW, 1.), outline);
			FillShader::Fill(Point(0., box.Bottom()), Point(boxW, 1.), outline);
			FillShader::Fill(Point(box.Left(), 0.), Point(1., boxH), outline);
			FillShader::Fill(Point(box.Right(), 0.), Point(1., boxH), outline);

			const Font &titleFont = FontSet::Get(16);
			const Font &bodyFont = FontSet::Get(14);
			titleFont.Draw({"【星穹白金特勤】", {static_cast<int>(boxW - 32.), Alignment::CENTER, Truncate::NONE}},
				Point(-boxW * 0.5 + 16., -24.), bright);
			bodyFont.Draw({"星网全息赞助信道连接中，请稍候…", {static_cast<int>(boxW - 32.), Alignment::CENTER, Truncate::NONE}},
				Point(-boxW * 0.5 + 16., 6.), medium);
		}

		bool KeyDown(SDL_Keycode, Uint16, const Command &, bool) override { return true; }
		bool Click(int, int, MouseButton, int) override { return true; }
		bool Drag(double, double) override { return true; }
		bool Release(int, int, MouseButton) override { return true; }
		bool Scroll(double, double) override { return true; }
		bool FingerDown(int, int, int) override { return true; }
		bool FingerMove(int, int, int) override { return true; }
		bool FingerUp(int, int, int) override { return true; }

	private:
		chrono::steady_clock::time_point startTime;
		bool dismissed = false;
	};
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
		Date deadline = player.GetDate() + deadlineDays;
		string payStr = Format::CreditString(payout, false);

		ostringstream oss;
		oss << "mission \"Aegis VIP Cargo\"\n";
		oss << "\tjob\n";
		oss << "\trepeat\n";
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
		oss << "\tdeadline " << deadline.Day() << " " << deadline.Month() << " " << deadline.Year() << "\n";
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
		if(g_adInFlight)
			return;
		UI *uiPtr = &ui;
		ui.Push(DialogPanel::CallFunctionIfOk([uiPtr, slot, receipt, onGranted = std::move(onGranted)]() mutable {
			if(g_adInFlight)
				return;
			g_adInFlight = true;
			auto pending = make_shared<AdPendingPanel>();
			uiPtr->Push(pending);
			weak_ptr<AdPendingPanel> weakPending = pending;
			PlatformMonetization::ShowRewardedAd(slot, [uiPtr, weakPending, receipt, onGranted = std::move(onGranted)](bool ok) mutable {
				g_adInFlight = false;
				if(auto alive = weakPending.lock())
					alive->Dismiss();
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



	weak_ptr<Panel> FindWeakPanel(const UI &ui, const Panel *self)
	{
		if(!self)
			return {};
		for(const auto &p : ui.Stack())
			if(p.get() == self)
				return p;
		return {};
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

		if(freeCargo <= 0 && freeBunks <= 0)
		{
			outSummary = "【星穹白金特勤】\n当前舰队已无剩余货舱与客舱空间，请先腾出舱容后再接入密使专单。";
			return 0;
		}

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

		// Fallback if both cargo and bunks are tiny (starter ship with small positive space).
		if(created == 0)
		{
			auto [dest, jumps] = pickTarget(0);
			bool isCargoFallback = (freeCargo > 0);
			int amount = isCargoFallback ? freeCargo : freeBunks;
			int64_t payout = static_cast<int64_t>((18000 + 12000 * jumps) * 1.65);
			if(CreateVipJob(player, dest, jumps, isCargoFallback, amount, payout, "E" + to_string(Random::Int(9999))))
			{
				++created;
				summary << "• 已置顶加急密函：" << amount << (isCargoFallback ? " 吨 → " : " 人 → ")
					<< FriendlyPlanetLabel(dest) << "（" << Format::CreditString(payout) << "）\n";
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
			const System *origin = player.GetSystem();
			const Planet *safePlanet = FindNearestFriendlyPort(player, origin);
			if(!safePlanet || !safePlanet->GetSystem())
				safePlanet = &player.StartData().GetPlanet();
			if(safePlanet && safePlanet->GetSystem())
			{
				const System *destSys = safePlanet->GetSystem();
				player.SetSystem(*destSys);
				player.SetPlanet(safePlanet);
				flagship->SetSystem(destSys);
				flagship->SetPlanet(safePlanet);
				for(const auto &s : player.Ships())
				{
					if(!s || s.get() == flagship || s->IsParked() || s->IsDestroyed() || s->CanBeCarried())
						continue;
					if(origin && s->GetSystem() == origin)
					{
						s->SetSystem(destSys);
						s->SetPlanet(safePlanet);
					}
				}
				outReceipt = "【星穹创伤小组 · 脱离回执】\n武装突击艇已成功突破火线，将旗舰及全舱货物安全拖回 "
					+ FriendlyPlanetLabel(safePlanet) + "（" + FriendlySystemLabel(destSys)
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



	const Planet *FindNearestFriendlyPort(const PlayerInfo &player, const System *origin)
	{
		if(const Planet *p = FindNearestFriendlyPlanet(player, origin))
			return p;
		if(player.GetPlanet())
			return player.GetPlanet();
		return nullptr;
	}



	string SalvageLootBriefing(const PlayerInfo &player, const string &itemLabel, const Planet *dest)
	{
		int rem = DailyRemaining(player, "aegis: salvage", SALVAGE_TUG_DAILY_LIMIT);
		return "【星穹白金特勤 · 武装打捞队】\n"
			"当前本舰货舱已无法容纳「" + itemLabel + "」。\n"
			"观看星网赞助回传后，白金武装拖船编队将把该批战利品直接托运并封存至最近友好星港："
			+ FriendlyPlanetLabel(dest) + " 仓库。\n"
			"（今日剩余配额：" + to_string(rem) + " / " + to_string(SALVAGE_TUG_DAILY_LIMIT) + "）";
	}



	string SalvageLootReceipt(const PlayerInfo &player, const string &itemLabel, int count, const Planet *dest)
	{
		int rem = DailyRemaining(player, "aegis: salvage", SALVAGE_TUG_DAILY_LIMIT);
		return "【白金武装拖船 · 托运回执】\n"
			"重型曳引编队已完成战利品吊装，已将 " + to_string(count) + " 件「" + itemLabel + "」"
			"安全存入 " + FriendlyPlanetLabel(dest) + " 星港仓库。\n"
			"（今日剩余配额：" + to_string(rem) + " / " + to_string(SALVAGE_TUG_DAILY_LIMIT) + "）";
	}



	string SalvageShipBriefing(const PlayerInfo &player, const string &shipLabel, const Planet *dest)
	{
		int rem = DailyRemaining(player, "aegis: salvage", SALVAGE_TUG_DAILY_LIMIT);
		return "【星穹白金特勤 · 武装打捞队】\n"
			"已检测到「" + shipLabel + "」处于俘获/缺员可拖曳状态。\n"
			"观看星网赞助回传后，白金拖船编队将立即接管并安全移交至 "
			+ FriendlyPlanetLabel(dest) + " 停机坪（封存待命）。\n"
			"（今日剩余配额：" + to_string(rem) + " / " + to_string(SALVAGE_TUG_DAILY_LIMIT) + "）";
	}



	bool ExecuteSalvageShipTow(PlayerInfo &player, const shared_ptr<Ship> &ship, const Planet *dest, string &outReceipt)
	{
		if(!ship || !dest)
			return false;

		if(!ship->IsYours())
		{
			if(const Government *gov = ship->GetGovernment())
				gov->Offend(ShipEvent::CAPTURE, ship->CrewValue());
			if(shared_ptr<Ship> you = player.FlagshipPtr())
			{
				ship->WasCaptured(you);
				player.CaptureShip(ship);
				for(const Ship::Bay &bay : ship->Bays())
				{
					if(bay.ship)
					{
						player.CaptureShip(bay.ship);
					}
				}
			}
			else
				player.CaptureShip(ship);
		}
		// Clear disabled state before parking, because PlayerInfo::ParkShip
		// forces isParked &= !ship->IsDisabled().
		ship->ApplyPlatinumRescue(0.35, 0., 0.);
		if(dest->GetSystem())
			ship->SetSystem(dest->GetSystem());
		ship->SetPlanet(dest);
		for(const Ship::Bay &bay : ship->Bays())
		{
			if(bay.ship)
			{
				if(dest->GetSystem())
					bay.ship->SetSystem(dest->GetSystem());
				bay.ship->SetPlanet(dest);
			}
		}
		player.ParkShip(ship.get(), true);
		ship->RemoveFromEngine();
		ConsumeDaily(player, "aegis: salvage");

		int rem = DailyRemaining(player, "aegis: salvage", SALVAGE_TUG_DAILY_LIMIT);
		string label = ship->GivenName().empty()
			? CjkDisplay::ObjectLabel("ship", ship->DisplayModelName())
			: ship->GivenName();
		outReceipt = "【白金武装拖船 · 移交回执】\n"
			"「" + label + "」已由武装拖船编队安全曳引至 " + FriendlyPlanetLabel(dest)
			+ " 停机坪并设为封存状态，随时可前往整编。\n"
			"（今日剩余配额：" + to_string(rem) + " / " + to_string(SALVAGE_TUG_DAILY_LIMIT) + "）";
		return true;
	}



	string DiplomaticBriefing(const PlayerInfo &player, bool isPlanet, const string &targetLabel)
	{
		int rem = DailyRemaining(player, "aegis: diplomatic", DIPLOMATIC_DAILY_LIMIT);
		string effect = isPlanet
			? "免费授予当前星港的临时着陆许可（不扣除任何信用点）。"
			: "免费签署本日临时停火豁免，解除当前星系敌对与勒索（不扣除任何信用点）。";
		return "【星穹白金特勤 · 外交特使豁免】\n"
			"目标对象：" + targetLabel + "\n"
			"观看星网赞助回传后，特勤外交官将通过星网仲裁信道" + effect + "\n"
			"（今日剩余配额：" + to_string(rem) + " / " + to_string(DIPLOMATIC_DAILY_LIMIT) + "）";
	}



	string DiplomaticReceipt(const PlayerInfo &player, bool isPlanet, const string &targetLabel)
	{
		int rem = DailyRemaining(player, "aegis: diplomatic", DIPLOMATIC_DAILY_LIMIT);
		string detail = isPlanet
			? "已签发 " + targetLabel + " 的白金外交临时着陆豁免，航站楼泊位已为您解锁。"
			: "已向 " + targetLabel + " 播发白金外交停火照会，本日敌对状态与买路金已免除。";
		return "【特勤外交官 · 无线电回执】\n" + detail + "\n"
			"（今日剩余配额：" + to_string(rem) + " / " + to_string(DIPLOMATIC_DAILY_LIMIT) + "）";
	}



	bool HasRemoteAssets(const PlayerInfo &player, const Ship *selectedShip)
	{
		const Planet *here = player.GetPlanet();
		const System *hereSys = player.GetSystem();
		if(!here)
			return false;

		if(selectedShip && selectedShip != player.Flagship() && !selectedShip->CanBeCarried()
			&& selectedShip->IsParked()
			&& (selectedShip->GetPlanet() != here || (hereSys && selectedShip->GetSystem() != hereSys)))
			return true;

		for(const auto &[p, hold] : player.PlanetaryStorage())
		{
			if(p && p != here && !hold.IsEmpty())
				return true;
		}
		return false;
	}



	string HyperLogisticsBriefing(const PlayerInfo &player, const Ship *selectedShip)
	{
		const Planet *here = player.GetPlanet();
		const System *hereSys = player.GetSystem();
		int rem = DailyRemaining(player, "aegis: logistics", HYPER_LOGISTICS_DAILY_LIMIT);
		bool hasRemoteShip = selectedShip && selectedShip != player.Flagship() && !selectedShip->CanBeCarried()
			&& selectedShip->IsParked()
			&& (selectedShip->GetPlanet() != here || (hereSys && selectedShip->GetSystem() != hereSys));

		if(hasRemoteShip)
		{
			string shipLabel = selectedShip->GivenName().empty()
				? CjkDisplay::ObjectLabel("ship", selectedShip->DisplayModelName())
				: selectedShip->GivenName();
			const Planet *srcPlanet = selectedShip->GetPlanet();
			return "【星穹白金特勤 · 超空间押运】\n"
				"即将把停靠在 " + FriendlyPlanetLabel(srcPlanet) + " 的「" + shipLabel + "」"
				"（及同港其余封存舰）跨星系押运至当前星港 " + FriendlyPlanetLabel(here) + "。\n"
				"（今日剩余配额：" + to_string(rem) + " / " + to_string(HYPER_LOGISTICS_DAILY_LIMIT) + "）";
		}

		return "【星穹白金特勤 · 超空间押运】\n"
			"即将把您在其他星港仓库封存的全部装备与物资一键押运至当前星港 "
			+ FriendlyPlanetLabel(here) + " 仓库。\n"
			"（今日剩余配额：" + to_string(rem) + " / " + to_string(HYPER_LOGISTICS_DAILY_LIMIT) + "）";
	}



	int ExecuteHyperLogistics(PlayerInfo &player, Ship *selectedShip, string &outReceipt)
	{
		const Planet *here = player.GetPlanet();
		const System *hereSys = player.GetSystem();
		if(!here)
			return 0;

		int movedShips = 0;
		int movedItems = 0;

		bool hasRemoteShip = selectedShip && selectedShip != player.Flagship() && !selectedShip->CanBeCarried()
			&& selectedShip->IsParked()
			&& (selectedShip->GetPlanet() != here || (hereSys && selectedShip->GetSystem() != hereSys));

		const Planet *srcPlanet = hasRemoteShip ? selectedShip->GetPlanet() : nullptr;
		const System *srcSys = hasRemoteShip ? selectedShip->GetSystem() : nullptr;

		if(hasRemoteShip)
		{
			for(const auto &s : player.Ships())
			{
				if(!s || s.get() == player.Flagship() || s->CanBeCarried() || !s->IsParked())
					continue;
				bool sameRemote = (s.get() == selectedShip)
					|| (srcPlanet && s->GetPlanet() == srcPlanet)
					|| (!srcPlanet && srcSys && s->GetSystem() == srcSys);
				if(sameRemote)
				{
					s->SetPlanet(here);
					if(hereSys)
						s->SetSystem(hereSys);
					for(const Ship::Bay &bay : s->Bays())
					{
						if(bay.ship)
						{
							bay.ship->SetPlanet(here);
							if(hereSys)
								bay.ship->SetSystem(hereSys);
						}
					}
					++movedShips;
				}
			}
		}

		// Also migrate remote planetary storage if no specific remote ship was selected,
		// or from the selected ship's original port (srcPlanet captured before moving).
		CargoHold &dstHold = player.StorageAt(here);
		vector<const Planet *> srcPlanets;
		for(const auto &[p, hold] : player.PlanetaryStorage())
		{
			if(!p || p == here)
				continue;
			if(hasRemoteShip && srcPlanet && p != srcPlanet)
				continue;
			if(!hold.IsEmpty())
				srcPlanets.push_back(p);
		}
		for(const Planet *p : srcPlanets)
		{
			CargoHold &srcHold = player.StorageAt(p);
			vector<pair<const Outfit *, int>> outfits(srcHold.Outfits().begin(), srcHold.Outfits().end());
			for(const auto &[outfit, count] : outfits)
			{
				if(outfit && count > 0)
				{
					movedItems += srcHold.Transfer(outfit, count, dstHold);
				}
			}
			vector<pair<string, int>> comms(srcHold.Commodities().begin(), srcHold.Commodities().end());
			for(const auto &[name, count] : comms)
			{
				if(count > 0)
				{
					movedItems += srcHold.Transfer(name, count, dstHold);
				}
			}
		}

		if(movedShips > 0 || movedItems > 0)
			player.UpdateCargoCapacities();

		ConsumeDaily(player, "aegis: logistics");
		int rem = DailyRemaining(player, "aegis: logistics", HYPER_LOGISTICS_DAILY_LIMIT);

		ostringstream oss;
		oss << "【超空间押运 · 签收回执】\n";
		if(movedShips > 0)
			oss << "已完成 " << movedShips << " 艘封存护航舰的跨星系押运，现已抵达 "
				<< FriendlyPlanetLabel(here) << " 停机坪。\n";
		if(movedItems > 0)
			oss << "已同步迁移 " << movedItems << " 件仓库装备/物资至 "
				<< FriendlyPlanetLabel(here) << " 仓库。\n";
		if(movedShips == 0 && movedItems == 0)
			oss << "本次航线未检索到需押运的远港封存舰船或物资。\n";
		oss << "（今日剩余配额：" << rem << " / " << HYPER_LOGISTICS_DAILY_LIMIT << "）";
		outReceipt = oss.str();
		return movedShips + movedItems;
	}
}

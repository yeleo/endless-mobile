/* MissionPanel.cpp
Copyright (c) 2014 by Michael Zahniser

Endless Sky is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version.

Endless Sky is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details.

You should have received a copy of the GNU General Public License along with
this program. If not, see <https://www.gnu.org/licenses/>.
*/



#include "MissionPanel.h"

#include "AegisPlatinum.h"

#include "GamepadCursor.h"
#include "text/Alignment.h"
#include "audio/Audio.h"
#include "Command.h"
#include "CoreStartData.h"
#include "DialogPanel.h"
#include "text/DisplayText.h"
#include "shader/FillShader.h"
#include "text/Font.h"
#include "text/FontSet.h"
#include "text/Format.h"
#include "GameData.h"
#include "GameWindow.h"
#include "Information.h"
#include "Interface.h"
#include "shader/LineShader.h"
#include "Mission.h"
#include "Planet.h"
#include "PlatformMonetization.h"
#include "PlayerInfo.h"
#include "shader/PointerShader.h"
#include "Preferences.h"
#include "shader/RingShader.h"
#include "Screen.h"
#include "Ship.h"
#include "image/Sprite.h"
#include "image/SpriteSet.h"
#include "shader/SpriteShader.h"
#include "System.h"
#include "TextArea.h"
#include "text/Truncate.h"
#include "UI.h"
#include "UiAudit.h"

#include "opengl.h"

#include <algorithm>
#include <cmath>
#include <sstream>

using namespace std;

namespace {
	constexpr int SIDE_WIDTH = 280;
	// Clear bottom-left ui/mission key (140 tall) and bottom-right map buttons (148 tall).
	constexpr double LEFT_BOTTOM_RESERVE = 144.;
	constexpr double RIGHT_BOTTOM_RESERVE = 152.;

	class ScissorGuard {
	public:
		ScissorGuard(double uiLeft, double uiTop, double uiRight, double uiBottom)
		{
			const int drawW = GameWindow::DrawWidth();
			const int drawH = GameWindow::DrawHeight();
			const int uiW = Screen::Width();
			const int uiH = Screen::Height();
			if(drawW <= 0 || drawH <= 0 || uiW <= 0 || uiH <= 0)
				return;
			const double scaleX = static_cast<double>(drawW) / uiW;
			const double scaleY = static_cast<double>(drawH) / uiH;
			GLint x0 = static_cast<GLint>(floor((uiLeft - Screen::Left()) * scaleX));
			GLint x1 = static_cast<GLint>(ceil((uiRight - Screen::Left()) * scaleX));
			GLint y0 = static_cast<GLint>(floor((Screen::Bottom() - uiBottom) * scaleY));
			GLint y1 = static_cast<GLint>(ceil((Screen::Bottom() - uiTop) * scaleY));
			x0 = clamp(x0, 0, drawW);
			x1 = clamp(x1, 0, drawW);
			y0 = clamp(y0, 0, drawH);
			y1 = clamp(y1, 0, drawH);
			glEnable(GL_SCISSOR_TEST);
			glScissor(x0, y0, max(0, x1 - x0), max(0, y1 - y0));
			active = true;
		}
		~ScissorGuard()
		{
			if(active)
				glDisable(GL_SCISSOR_TEST);
		}
		ScissorGuard(const ScissorGuard &) = delete;
		ScissorGuard &operator=(const ScissorGuard &) = delete;
	private:
		bool active = false;
	};

	// Check if the mission involves the given system,
	bool Involves(const Mission &mission, const System *system)
	{
		if(!system)
			return false;

		if(mission.Destination()->IsInSystem(system))
			return true;

		for(const System *waypoint : mission.Waypoints())
			if(waypoint == system)
				return true;

		for(const Planet *stopover : mission.Stopovers())
			if(stopover->IsInSystem(system))
				return true;

		for(const System *mark : mission.MarkedSystems())
			if(mark == system)
				return true;

		return false;
	}

	size_t MaxDisplayedMissions(bool onRight)
	{
		const double topEdge = onRight ? Screen::SafeTopRightEdge() : Screen::SafeTopEdge();
		const double botReserve = onRight ? RIGHT_BOTTOM_RESERVE : LEFT_BOTTOM_RESERVE;
		const double usable = Screen::SafeBottomEdge() - botReserve - topEdge - 40.;
		return static_cast<unsigned>(max(0, static_cast<int>(floor(usable / 20.))));
	}

	// Compute the required scroll amount for the given list of jobs/missions.
	void ScrollMissionList(const list<Mission> &missionList, const list<Mission>::const_iterator &it,
		double &sideScroll, bool checkVisibility)
	{
		// We don't need to scroll at all if the selection must be within the viewport. The current
		// scroll could be non-zero if missions were added/aborted, so return the delta that will reset it.
		const auto maxViewable = MaxDisplayedMissions(checkVisibility);
		const auto missionCount = missionList.size();
		if(missionCount < maxViewable)
			sideScroll = 0;
		else
		{
			const auto countBefore = static_cast<size_t>(checkVisibility
					? count_if(missionList.begin(), it, [](const Mission &m) { return m.IsVisible(); })
					: distance(missionList.begin(), it));

			const auto maximumScroll = (missionCount - maxViewable) * 20.;
			const auto pageScroll = maxViewable * 20.;
			const auto desiredScroll = countBefore * 20.;
			const auto bottomOfPage = sideScroll + pageScroll;
			if(desiredScroll < sideScroll)
			{
				// Scroll upwards.
				sideScroll = desiredScroll;
			}
			else if(desiredScroll > bottomOfPage)
			{
				// Scroll downwards (but not so far that the list's bottom sprite comes upwards further than needed).
				sideScroll = min(maximumScroll, sideScroll + (desiredScroll - bottomOfPage));
			}
		}
	}

	bool PrevMission(const list<Mission> &missionList, list<Mission>::const_iterator &it)
	{
		// Find the first visible mission
		list<Mission>::const_iterator itFirst;
		for(itFirst = missionList.begin(); itFirst != missionList.end(); ++itFirst)
		{
			if(itFirst->IsVisible())
				break;
		}
		// cover edge cases
		if(itFirst == missionList.end())
			return false;
		if(itFirst == it)
			return true;
		if(it == missionList.begin() || it == missionList.end() || !it->IsVisible())
		{
			it = itFirst;
			return true;
		}
		// work our way backwards until we find the next visible mission
		do
		{
			--it;
			if(it->IsVisible())
				return true;
		}
		while(it != missionList.begin());

		// We should never reach here.
		it = itFirst;
		return true;
	}
	bool NextMission(const list<Mission> &missionList, list<Mission>::const_iterator &it)
	{
		// Find the last visible mission
		list<Mission>::const_iterator itLast = missionList.end();
		for(auto it2 = missionList.begin(); it2 != missionList.end(); ++it2)
		{
			if(it2->IsVisible())
				itLast = it2;
		}
		// cover edge cases
		if(itLast == missionList.end())
			return false;
		if(itLast == it)
			return true;
		if(it == itLast || it == missionList.end() || !it->IsVisible())
		{
			it = itLast;
			return true;
		}
		// work our way forwards until we find the next visible mission
		for(; it != missionList.end(); ++it)
		{
			++it;
			if(it->IsVisible())
				return true;
		}

		// We should never reach here.
		it = itLast;
		return false;
	}
}



// Open the missions panel directly.
MissionPanel::MissionPanel(PlayerInfo &player)
	: MapPanel(player),
	missionInterface(GameData::Interfaces().Get("mission")),
	available(player.AvailableJobs()),
	accepted(player.Missions()),
	availableIt(player.AvailableJobs().begin()),
	acceptedIt(player.AvailableJobs().empty() ? accepted.begin() : accepted.end()),
	tooltip(150, Alignment::LEFT, Tooltip::Direction::DOWN_RIGHT, Tooltip::Corner::BOTTOM_LEFT,
		GameData::Colors().Get("tooltip background"), GameData::Colors().Get("medium"))
{
	// Re-do job sorting since something could have changed
	player.SortAvailable();

	while(acceptedIt != accepted.end() && !acceptedIt->IsVisible())
		++acceptedIt;

	InitTextArea();

	// Select the first available or accepted mission in the currently selected
	// system, or along the travel plan.
	if(!FindMissionForSystem(selectedSystem) && player.HasTravelPlan())
	{
		const auto &tp = player.TravelPlan();
		for(auto it = tp.crbegin(); it != tp.crend(); ++it)
			if(FindMissionForSystem(*it))
				break;
	}

	SetSelectedScrollAndCenter(true);
}



// Switch to the missions panel from another map panel.
MissionPanel::MissionPanel(const MapPanel &panel)
	: MapPanel(panel),
	missionInterface(GameData::Interfaces().Get("mission")),
	available(player.AvailableJobs()),
	accepted(player.Missions()),
	availableIt(player.AvailableJobs().begin()),
	acceptedIt(player.AvailableJobs().empty() ? accepted.begin() : accepted.end()),
	availableScroll(0), acceptedScroll(0), dragSide(0),
	tooltip(150, Alignment::LEFT, Tooltip::Direction::DOWN_RIGHT, Tooltip::Corner::BOTTOM_LEFT,
		GameData::Colors().Get("tooltip background"), GameData::Colors().Get("medium"))
{
	Audio::Pause();

	// Re-do job sorting since something could have changed
	player.SortAvailable();

	// In this view, always color systems based on player reputation.
	commodity = SHOW_REPUTATION;

	while(acceptedIt != accepted.end() && !acceptedIt->IsVisible())
		++acceptedIt;

	InitTextArea();

	// Select the first available or accepted mission in the currently selected
	// system, or along the travel plan.
	if(!FindMissionForSystem(selectedSystem)
		&& !(player.GetSystem() != selectedSystem && FindMissionForSystem(player.GetSystem()))
		&& player.HasTravelPlan())
	{
		const auto &tp = player.TravelPlan();
		for(auto it = tp.crbegin(); it != tp.crend(); ++it)
			if(FindMissionForSystem(*it))
				break;
	}

	SetSelectedScrollAndCenter();
}



void MissionPanel::Step()
{
	MapPanel::Step();

	// If a job or mission that launches the player triggers,
	// immediately close the map.
	if(player.ShouldLaunch())
		GetUI().Pop(this);

	if(GetUI().IsTop(this) && player.GetPlanet() && player.GetDate() >= player.StartData().GetDate() + 12)
		DoHelp("map advanced");
	DoHelp("jobs");

	if(GetUI().IsTop(this) && !fromMission)
	{
		Mission *mission = player.MissionToOffer(Mission::JOB_BOARD);
		if(mission)
		{
			// Prevent dragging while a mission is offering, to make sure
			// the screen fully pans to the destination system.
			canDrag = false;

			// Only highlight and pan to the destination if the mission is visible.
			// Otherwise, pan to the player's current system.
			specialSystem = mission->IsVisible() ? mission->Destination()->GetSystem() : nullptr;
			CenterOnSystem(specialSystem ? specialSystem : player.GetSystem());

			mission->Do(Mission::OFFER, player, &GetUI());
		}
		else
		{
			canDrag = true;
			specialSystem = nullptr;
			player.HandleBlockedMissions(Mission::JOB_BOARD, GetUI());
		}
	}
}



void MissionPanel::Draw()
{
	MapPanel::Draw();

	// Update the tooltip timer.
	if(hoverSort >= 0)
		tooltip.IncrementCount();
	else
		tooltip.DecrementCount();

	const Set<Color> &colors = GameData::Colors();

	const Color &routeColor = *colors.Get("mission route");
	const Ship *flagship = player.Flagship();
	const double jumpRange = flagship ? flagship->JumpNavigation().JumpRange() : 0.;
	const System *previous = player.GetSystem();
	const vector<const System *> plan = distance.Plan(*selectedSystem);
	for(auto it = plan.rbegin(); it != plan.rend(); ++it)
	{
		const System *next = *it;

		bool isJump, isWormhole, isMappable;
		if(!GetTravelInfo(previous, next, jumpRange, isJump, isWormhole, isMappable, nullptr))
			break;
		if(isWormhole && !isMappable)
			continue;

		Point from = Zoom() * (previous->Position() + center);
		Point to = Zoom() * (next->Position() + center);
		const Point unit = (to - from).Unit();
		from += LINK_OFFSET * unit;
		to -= LINK_OFFSET * unit;

		// Non-hyperspace jumps are drawn with a dashed line.
		if(isJump)
			LineShader::DrawDashed(from, to, unit, 3.f, routeColor, 11., 4.);
		else
			LineShader::Draw(from, to, 3.f, routeColor);

		previous = next;
	}

	const Color &availableColor = *colors.Get("available back");
	const Color &unavailableColor = *colors.Get("unavailable back");
	const Color &currentColor = *colors.Get("active back");
	const Color &blockedColor = *colors.Get("blocked back");
	if(availableIt != available.end() && availableIt->Destination())
		DrawMissionSystem(*availableIt, CanAccept() ? availableColor : unavailableColor);
	if(acceptedIt != accepted.end() && acceptedIt->Destination())
		DrawMissionSystem(*acceptedIt, IsSatisfied(*acceptedIt) ? currentColor : blockedColor);

	const double safeLeft = Screen::SafeLeftEdge();
	const double safeRight = Screen::SafeRightEdge();
	const double safeTopLeft = Screen::SafeTopEdge();
	const double safeTopRight = Screen::SafeTopRightEdge();

	Point pos;
	if(player.GetPlanet())
	{
		pos = DrawPanel(
			Point(safeLeft, safeTopLeft - availableScroll),
			"Missions available here:",
			available.size(),
			true);
		DrawList(available, pos, availableIt, true);
	}

	pos = DrawPanel(
		Point(safeRight - SIDE_WIDTH, safeTopRight - acceptedScroll),
		"Your current missions:",
		AcceptedVisible());
	DrawList(accepted, pos, acceptedIt);

	// Now that the mission lists and map elements are drawn, draw the top-most UI elements.
	DrawKey();
	DrawMissionInfo();
	DrawTooltips();
	FinishDrawing("is missions");
}



void MissionPanel::UpdateTooltipActivation()
{
	MapPanel::UpdateTooltipActivation();
	tooltip.UpdateActivationCount();
}



// Only override the ones you need; the default action is to return false.
bool MissionPanel::KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress)
{
	UI::UISound sound = UI::UISound::NORMAL;
	if(command.Has(Command::HELP))
	{
		sound = UI::UISound::NONE;
		DoHelp("jobs", true);
		DoHelp("map advanced", true);
	}
	else if(key == 'a' && CanAccept())
	{
		Accept((mod & KMOD_CTRL));
		if(returnGamepadCursorToAvailableMissions)
		{
			if(availableIt != available.end() || SelectAnyMission())
				controllerFocus = FOCUS_DETAIL;
		}
		return true;
	}
	else if(key == 'A' || (key == 'a' && (mod & KMOD_SHIFT)))
	{
		if(acceptedIt != accepted.end() && acceptedIt->IsVisible())
			GetUI().Push(DialogPanel::CallFunctionIfOk(this, &MissionPanel::AbortMission,
				"Abort mission \"" + acceptedIt->DisplayName() + "\"?"));
		if(returnGamepadCursorToAvailableMissions)
		{
			if(availableIt != available.end() || SelectAnyMission())
				controllerFocus = FOCUS_DETAIL;
		}
		return true;
	}
	else if(key == SDLK_LEFT && availableIt == available.end())
	{
		// Switch to the first mission in the "available missions" list.
		acceptedIt = accepted.end();
		availableIt = available.begin();
	}
	else if(key == SDLK_RIGHT && acceptedIt == accepted.end() && AcceptedVisible())
	{
		// Switch to the first mission in the "accepted missions" list.
		availableIt = available.end();
		acceptedIt = accepted.begin();
		while(acceptedIt != accepted.end() && !acceptedIt->IsVisible())
			++acceptedIt;
	}
	else if(key == SDLK_UP)
	{
		SelectAnyMission();
		// Select the previous mission, which may be at the end of the list.
		if(availableIt != available.end())
		{
			// All available missions are, by definition, visible.
			if(availableIt == available.begin())
				availableIt = available.end();
			--availableIt;
		}
		else if(acceptedIt != accepted.end())
		{
			// Skip over any invisible, accepted missions.
			do {
				if(acceptedIt == accepted.begin())
					acceptedIt = accepted.end();
				--acceptedIt;
			} while(!acceptedIt->IsVisible());
		}
	}
	else if(key == SDLK_DOWN)
	{
		if(SelectAnyMission())
		{
			// A mission was just auto-selected. Nothing else to do here.
		}
		else if(availableIt != available.end())
		{
			++availableIt;
			if(availableIt == available.end())
				availableIt = available.begin();
		}
		else if(acceptedIt != accepted.end())
		{
			do {
				++acceptedIt;
				if(acceptedIt == accepted.end())
					acceptedIt = accepted.begin();
			} while(!acceptedIt->IsVisible());
		}
	}
	else if((key == 'R' || (key == 'r' && (mod & KMOD_SHIFT))) && PlatformMonetization::IsAvailable())
	{
		if(!player.GetPlanet() || !player.GetPlanet()->GetPort().HasService(Port::ServicesType::JobBoard))
		{
			GetUI().Push(DialogPanel::Info("【星穹白金特勤】\n请在停靠有委托板的星港后再接入密使专单。"));
			return true;
		}
		if(player.Cargo().Free() <= 0 && player.Cargo().BunksFree() <= 0)
		{
			GetUI().Push(DialogPanel::Info("【星穹白金特勤】\n当前舰队已无剩余货舱与客舱空间，请先腾出舱容后再接入密使专单。"));
			return true;
		}
		if(!AegisPlatinum::CanUseDaily(player, "aegis: vip", AegisPlatinum::VIP_DAILY_LIMIT))
		{
			GetUI().Push(DialogPanel::Info("【星穹白金特勤】\n今日密使专单配额已用尽（5/5），请明日再来核验暗号。"));
			return true;
		}
		int rem = AegisPlatinum::DailyRemaining(player, "aegis: vip", AegisPlatinum::VIP_DAILY_LIMIT);
		string briefing = "【星穹白金特勤 · 密使专单】\n检测到您的剩余舱容可接入高优先级加急渠道（今日剩余 "
			+ to_string(rem) + " / " + to_string(AegisPlatinum::VIP_DAILY_LIMIT)
			+ " 次）。\n\n本次星网调度费由「星网财团 15 秒全息赞助」代付，核验后将立即在委托板置顶 1–2 条高薪满载专单。是否接入？";
		UI *uiPtr = &GetUI();
		PlayerInfo *playerPtr = &player;
		weak_ptr<Panel> weakSelf = AegisPlatinum::FindWeakPanel(*uiPtr, this);
		AegisPlatinum::RequestService(*uiPtr, PlatformMonetization::AdSlot::VIP_CONTRACT, briefing, "",
			[weakSelf, playerPtr, uiPtr]() {
				string summary;
				int count = AegisPlatinum::DispatchVipContracts(*playerPtr, summary);
				playerPtr->Save();
				if(count > 0)
				{
					if(auto alive = weakSelf.lock())
					{
						auto *self = static_cast<MissionPanel *>(alive.get());
						self->availableIt = self->available.begin();
						self->acceptedIt = self->accepted.end();
						self->availableScroll = 0;
						self->SetSelectedScrollAndCenter();
					}
				}
				if(!summary.empty())
					uiPtr->Push(DialogPanel::Info(summary));
			});
		return true;
	}
	else
		return MapPanel::KeyDown(key, mod, command, isNewPress);

	// To reach here, we changed the selected mission. Scroll the active
	// mission list, update the selected system, and pan the map.
	SetSelectedScrollAndCenter();

	UI::PlaySound(sound);
	return true;
}



bool MissionPanel::Click(int x, int y, MouseButton button, int clicks)
{
	if(button != MouseButton::LEFT)
		return MapPanel::Click(x, y, button, clicks);

	dragSide = 0;

	const double safeLeft = Screen::SafeLeftEdge();
	const double safeRight = Screen::SafeRightEdge();
	const double safeTopLeft = Screen::SafeTopEdge();
	const double safeTopRight = Screen::SafeTopRightEdge();

	if(x >= Screen::Left() && x < safeLeft + SIDE_WIDTH && y <= Screen::SafeBottomEdge() - LEFT_BOTTOM_RESERVE)
	{
		// Panel header (generous touch height for sorter buttons)
		if(y + static_cast<int>(availableScroll) < safeTopLeft + 34)
		{
			dragSide = -1;
			if(y + static_cast<int>(availableScroll) < safeTopLeft + 6)
				return false;
			int sortIdx = -1;
			if(x >= safeLeft + SIDE_WIDTH - 134 && x <= safeLeft + SIDE_WIDTH - 4)
				sortIdx = clamp(static_cast<int>((x - (safeLeft + SIDE_WIDTH - 134)) / 32.), 0, 3);
			if(sortIdx < 0)
				sortIdx = hoverSort;
			if(sortIdx >= 0)
			{
				if(sortIdx == 0)
					player.ToggleSortSeparateDeadline();
				else if(sortIdx == 1)
					player.ToggleSortSeparatePossible();
				else if(sortIdx == 2)
				{
					player.NextAvailableSortType();
					tooltip.Clear();
				}
				else if(sortIdx == 3)
					player.ToggleSortAscending();
				UI::PlaySound(UI::UISound::NORMAL);
				return true;
			}
			return false;
		}
		// Available missions (compensate for the 8px separator gap just like DrawList)
		double rowY = safeTopLeft + 36. - availableScroll;
		bool separated = false;
		unsigned index = 0;
		for(auto it = available.begin(); it != available.end(); ++it, ++index)
		{
			if(!it->IsVisible())
				continue;
			if(!separated && ((player.ShouldSortSeparateDeadline() && it->Deadline())
				|| (player.ShouldSortSeparatePossible() && !it->CanAccept(player))))
			{
				rowY += 8.;
				separated = true;
			}
			if(y >= rowY && y < rowY + 20.)
				break;
			rowY += 20.;
		}
		if(index < available.size())
		{
			const auto lastAvailableIt = availableIt;
			availableIt = available.begin();
			while(index--)
				++availableIt;
			acceptedIt = accepted.end();
			dragSide = -1;
			if(availableIt == lastAvailableIt)
			{
				CycleInvolvedSystems(*availableIt);
				return true;
			}
			SetSelectedScrollAndCenter();
			return true;
		}
	}
	else if(x >= safeRight - SIDE_WIDTH && x <= Screen::Right() && y <= Screen::SafeBottomEdge() - RIGHT_BOTTOM_RESERVE)
	{
		// Accepted missions
		int index = max(0, static_cast<int>((y + acceptedScroll - 36. - safeTopRight) / 20.));
		if(index < AcceptedVisible())
		{
			const auto lastAcceptedIt = acceptedIt;
			acceptedIt = accepted.begin();
			while(index || !acceptedIt->IsVisible())
			{
				index -= acceptedIt->IsVisible();
				++acceptedIt;
			}
			availableIt = available.end();
			dragSide = 1;
			if(lastAcceptedIt == acceptedIt)
			{
				CycleInvolvedSystems(*acceptedIt);
				return true;
			}
			SetSelectedScrollAndCenter();
			return true;
		}
	}

	// Figure out if a system was clicked on.
	const System *system = ClickedSystem(x, y);
	if(system)
	{
		Select(system);
		int options = available.size() + accepted.size();
		// If you just aborted your last mission, it is possible that neither
		// iterator is valid. In that case, start over from the beginning.
		if(availableIt == available.end() && acceptedIt == accepted.end())
		{
			if(!available.empty())
				availableIt = available.begin();
			else
				acceptedIt = accepted.begin();
		}

		// When clicking a new system, select the first available mission
		// (instead of continuing from wherever the iterator happens to be)
		if((availableIt != available.end() && !Involves(*availableIt, system)) ||
			(acceptedIt != accepted.end() && !Involves(*acceptedIt, system)))
		{
			auto firstExistingIt = find_if(available.begin(), available.end(),
				[&system](const Mission &m) { return Involves(m, system); });

			if(firstExistingIt != available.end())
			{
				availableIt = firstExistingIt;
				acceptedIt = accepted.end();
			}
			else
			{
				firstExistingIt = find_if(accepted.begin(), accepted.end(),
					[&system](const Mission &m) { return m.IsVisible() && Involves(m, system); });

				if(firstExistingIt != accepted.end())
				{
					availableIt = available.end();
					acceptedIt = firstExistingIt;
				}
			}
		}
		else while(options--)
		{
			if(availableIt != available.end())
			{
				++availableIt;
				if(availableIt == available.end())
				{
					if(!accepted.empty())
						acceptedIt = accepted.begin();
					else
						availableIt = available.begin();
				}
			}
			else if(acceptedIt != accepted.end())
			{
				++acceptedIt;
				if(acceptedIt == accepted.end())
				{
					if(!available.empty())
						availableIt = available.begin();
					else
						acceptedIt = accepted.begin();
				}
			}
			if(acceptedIt != accepted.end() && !acceptedIt->IsVisible())
				continue;

			if(availableIt != available.end() && Involves(*availableIt, system))
				break;
			if(acceptedIt != accepted.end() && Involves(*acceptedIt, system))
				break;
		}
		// Make sure invisible missions are never selected, even if there were
		// no other missions in this system.
		if(acceptedIt != accepted.end() && !acceptedIt->IsVisible())
			acceptedIt = accepted.end();
		// Scroll the relevant panel so that the mission highlighted is visible.
		if(availableIt != available.end())
			ScrollMissionList(available, availableIt, availableScroll, false);
		else if(acceptedIt != accepted.end())
			ScrollMissionList(accepted, acceptedIt, acceptedScroll, true);
	}

	return true;
}



bool MissionPanel::Drag(double dx, double dy)
{
	if(dragSide < 0)
	{
		const double maxScroll = max(0., available.size() * 20. + 48. - (Screen::SafeBottomEdge() - LEFT_BOTTOM_RESERVE - Screen::SafeTopEdge()));
		availableScroll = max(0., min(maxScroll, availableScroll - dy));
	}
	else if(dragSide > 0)
	{
		const double maxScroll = max(0., accepted.size() * 20. + 48. - (Screen::SafeBottomEdge() - RIGHT_BOTTOM_RESERVE - Screen::SafeTopRightEdge()));
		acceptedScroll = max(0., min(maxScroll, acceptedScroll - dy));
	}
	else if(canDrag)
		MapPanel::Drag(dx, dy);

	return true;
}



// Check to see if the mouse is over either of the mission lists.
bool MissionPanel::Hover(int x, int y)
{
	dragSide = 0;
	int oldSort = hoverSort;
	hoverSort = -1;
	const double safeLeft = Screen::SafeLeftEdge();
	const double safeRight = Screen::SafeRightEdge();
	const double safeTopLeft = Screen::SafeTopEdge();
	const double safeTopRight = Screen::SafeTopRightEdge();
	if(x >= Screen::Left() && x < safeLeft + SIDE_WIDTH && y <= Screen::SafeBottomEdge() - LEFT_BOTTOM_RESERVE)
	{
		int availIndex = max(0, static_cast<int>((y + availableScroll - 36. - safeTopLeft) / 20.));
		if(availIndex < static_cast<int>(available.size()))
			dragSide = -1;

		// Hovering over sort buttons (4th arrow no longer clipped)
		if(y + availableScroll < safeTopLeft + 34. && y >= safeTopLeft + 6.
			&& x >= safeLeft + SIDE_WIDTH - 134. && x <= safeLeft + SIDE_WIDTH - 4.)
		{
			dragSide = -1;
			hoverSort = static_cast<int>((x - (safeLeft + SIDE_WIDTH - 134.)) / 32.);
			if(hoverSort > 3)
				hoverSort = -1;
		}
	}
	else if(x >= safeRight - SIDE_WIDTH && x <= Screen::Right() && y <= Screen::SafeBottomEdge() - RIGHT_BOTTOM_RESERVE)
	{
		// Fix: use acceptedScroll and safeTopRight for right list.
		int acceptedIndex = max(0, static_cast<int>((y + acceptedScroll - 36. - safeTopRight) / 20.));
		if(acceptedIndex < AcceptedVisible())
			dragSide = 1;
	}

	if(oldSort != hoverSort)
		tooltip.Clear();

	return dragSide || MapPanel::Hover(x, y);
}



bool MissionPanel::Scroll(double dx, double dy)
{
	if(dragSide)
		return Drag(0., dy * Preferences::ScrollSpeed());

	return MapPanel::Scroll(dx, dy);
}



bool MissionPanel::ControllerTriggerPressed(SDL_GameControllerAxis axis, bool positive)
{
	// We only care about controller events if the user has selected the detail panels
	if(controllerFocus == FOCUS_DETAIL &&
	   (axis == SDL_CONTROLLER_AXIS_LEFTX ||
	    axis == SDL_CONTROLLER_AXIS_LEFTY))
	{
		if(axis == SDL_CONTROLLER_AXIS_LEFTX)
		{
			if(positive && availableIt != available.end())
			{
				if(NextMission(accepted, acceptedIt))
					availableIt = available.end();
			}
			else if(!positive && acceptedIt != accepted.end())
			{
				if(NextMission(available, availableIt))
					acceptedIt = accepted.end();
			}
		}
		else if(axis == SDL_CONTROLLER_AXIS_LEFTY)
		{
			if(acceptedIt != accepted.end())
			{
				if(positive)
					NextMission(accepted, acceptedIt);
				else
					PrevMission(accepted, acceptedIt);
			}
			else if(availableIt != available.end())
			{
				if(positive)
					NextMission(available, availableIt);
				else
					PrevMission(available, availableIt);
			}
			// else nothing available? change controller focus?
		}

		return true;
	}
	else
	{
		// let the parent class decide what to do
		auto oldFocus = controllerFocus;
		bool ret = MapPanel::ControllerTriggerPressed(axis, positive);
		if(oldFocus != FOCUS_DETAIL && controllerFocus == FOCUS_DETAIL)
		{
			// We are newly selected.
			if(availableIt != available.end() || acceptedIt != accepted.end() || SelectAnyMission())
			{
				// We move the cursor in the draw step
			}
			else
			{
				// No missions avaialble. Go back to where we just were.
				controllerFocus = oldFocus;
			}
		}
		return ret;
	}
	return false;
}



bool MissionPanel::ControllerButtonDown(SDL_GameControllerButton button)
{
	if(controllerFocus == FOCUS_DETAIL)
	{
		if(button == SDL_CONTROLLER_BUTTON_A)
		{
			// Switch to the buttons, defaulting to the Accept button.
			controllerFocus = FOCUS_BUTTONS;
			auto ui = GameData::Interfaces().Get("mission");
			GamepadCursor::SetPosition(ui->GetBox("_Accept Mission").Center());
			// we want to come back here after the mission is accepted/canceled
			returnGamepadCursorToAvailableMissions = true;
		}
		return true;
	}
	return MapPanel::ControllerButtonDown(button);
}



void MissionPanel::Resize()
{
	ResizeTextArea();
}



void MissionPanel::InitTextArea()
{
	description = make_shared<TextArea>();
	description->SetFont(FontSet::Get(Preferences::GetFontSize()));
	description->SetAlignment(Preferences::GetTextAlignment());
	description->SetColor(*GameData::Colors().Get("bright"));
	ResizeTextArea();
}



void MissionPanel::ResizeTextArea() const
{
	description->SetRect(missionInterface->GetBox("description"));
}



void MissionPanel::SetSelectedScrollAndCenter(bool immediate)
{
	// Auto select the destination system for the current mission.
	if(availableIt != available.end())
	{
		selectedSystem = availableIt->Destination()->GetSystem();
		UpdateCache();
		ScrollMissionList(available, availableIt, availableScroll, false);
	}
	else if(acceptedIt != accepted.end())
	{
		selectedSystem = acceptedIt->Destination()->GetSystem();
		UpdateCache();
		ScrollMissionList(accepted, acceptedIt, acceptedScroll, true);
	}

	// Center on the selected system.
	CenterOnSystem(selectedSystem, immediate);

	cycleInvolvedIndex = 0;
}



void MissionPanel::DrawKey() const
{
	static const string CONDITIONS[] = {
		"available",
		"unavailable",
		"active",
		"blocked",
		"waypoint"
	};
	int selected = -1;
	if(availableIt != available.end())
		selected = 0 + !CanAccept();
	if(acceptedIt != accepted.end() && acceptedIt->Destination())
		selected = 2 + !IsSatisfied(*acceptedIt);

	Information info;
	if(selected >= 0)
		info.SetCondition(CONDITIONS[selected]);
	GameData::Interfaces().Get("map: mission view: key")->Draw(info);
}



// Highlight the systems associated with the given mission (i.e. destination and
// waypoints) by drawing colored rings around them.
void MissionPanel::DrawMissionSystem(const Mission &mission, const Color &color) const
{
	auto toVisit = set<const System *>{mission.Waypoints()};
	toVisit.insert(mission.MarkedSystems().begin(), mission.MarkedSystems().end());
	toVisit.insert(mission.TrackedSystems().begin(), mission.TrackedSystems().end());
	for(const Planet *planet : mission.Stopovers())
		toVisit.insert(planet->GetSystem());
	auto hasVisited = set<const System *>{mission.VisitedWaypoints()};
	hasVisited.insert(mission.UnmarkedSystems().begin(), mission.UnmarkedSystems().end());
	for(const Planet *planet : mission.VisitedStopovers())
		hasVisited.insert(planet->GetSystem());

	const Color &waypoint = *GameData::Colors().Get("waypoint back");
	const Color &visited = *GameData::Colors().Get("faint");

	double zoom = Zoom();
	auto drawRing = [&](const System *system, const Color &drawColor)
		{ RingShader::Add(zoom * (system->Position() + center), 22.f, 20.5f, drawColor); };

	RingShader::Bind();
	{
		// Draw a colored ring around the destination system.
		drawRing(mission.Destination()->GetSystem(), color);
		// Draw bright rings around systems that still need to be visited.
		for(const System *system : toVisit)
			drawRing(system, waypoint);
		// Draw faint rings around systems already visited for this mission.
		for(const System *system : hasVisited)
			drawRing(system, visited);
	}
	RingShader::Unbind();
}



// Draw the background for the lists of available and accepted missions (based on pos).
Point MissionPanel::DrawPanel(Point pos, const string &label, int entries, bool sorter) const
{
	const Color &back = *GameData::Colors().Get("map side panel background");
	const Color &text = *GameData::Colors().Get("medium");
	const Color separatorLine = text.Opaque();
	const Color &title = *GameData::Colors().Get("bright");
	const Color &highlight = *GameData::Colors().Get("dim");

	const double clipTop = sorter ? Screen::SafeTopEdge() : Screen::SafeTopRightEdge();
	const double clipBottom = Screen::SafeBottomEdge() - (sorter ? LEFT_BOTTOM_RESERVE : RIGHT_BOTTOM_RESERVE);
	const double rawBottom = pos.Y() + 20 * entries + 40;
	const double drawTop = max(pos.Y(), clipTop);
	const double drawBottom = min(rawBottom, clipBottom);

	// Draw the panel clipped strictly to [clipTop, clipBottom] so side borders never poke
	// up into the top-right capsule gap or down into the bottom-left mission key / map buttons.
	Point size(SIDE_WIDTH, 20 * entries + 40);
	const Sprite *left = SpriteSet::Get("ui/left edge");
	const Sprite *right = SpriteSet::Get("ui/right edge");
	const Sprite *bottom = SpriteSet::Get("ui/bottom edge");
	if(drawBottom > drawTop)
	{
		if(UiAudit::Active())
			UiAudit::RecordCard(sorter ? "mission_left_list" : "mission_right_list",
				Rectangle::FromCorner(Point(pos.X(), drawTop), Point(size.X(), drawBottom - drawTop)));
		ScissorGuard scissor(pos.X() - left->Width() - 2., drawTop - 2., pos.X() + size.X() + right->Width() + 2., drawBottom + 2.);
		FillShader::Fill(Rectangle::FromCorner(Point(pos.X(), drawTop), Point(size.X(), drawBottom - drawTop)), back);

		// Side edges clipped cleanly to the panel vertical span.
		double dy = .5 * left->Height();
		Point edgePos(pos.X() + .5 * size.X(), drawBottom);
		Point leftOff(-.5 * (size.X() + left->Width()), 0.);
		Point rightOff(.5 * (size.X() + right->Width()), 0.);
		while(dy && edgePos.Y() > drawTop)
		{
			edgePos.Y() -= dy;
			SpriteShader::Draw(left, edgePos + leftOff);
			SpriteShader::Draw(right, edgePos + rightOff);
			edgePos.Y() -= dy;
		}
	}
	// Clean closed top border (eliminates hollow/open frame below top-right capsule safe inset).
	const Color borderLine(.45f, .48f, .52f, .78f);
	if(clipTop > Screen::Top() + 1.)
	{
		FillShader::Fill(Point(pos.X() + .5 * size.X(), drawTop), Point(size.X() + 2., 1.5), borderLine);
		FillShader::Fill(Point(pos.X() - .5, .5 * (drawTop + drawBottom)), Point(1.2, max(0., drawBottom - drawTop)), borderLine);
		FillShader::Fill(Point(pos.X() + size.X() + .5, .5 * (drawTop + drawBottom)), Point(1.2, max(0., drawBottom - drawTop)), borderLine);
	}
	// Clean closed bottom edge right at the visible bottom (never overlaps bottom-left legend).
	if(drawBottom >= drawTop)
	{
		if(rawBottom <= clipBottom + 1.)
			SpriteShader::Draw(bottom, Point(pos.X() + .5 * size.X(), drawBottom + .5 * bottom->Height()));
		else
			FillShader::Fill(Point(pos.X() + .5 * size.X(), drawBottom), Point(size.X() + 2., 1.5), borderLine);
	}

	const Font &font = FontSet::Get(14);
	pos += Point(10., 10. + (20. - font.Height()) * .5);

	// Panel sorting
	const Sprite *rush[2] = {
			SpriteSet::Get("ui/sort rush include"), SpriteSet::Get("ui/sort rush separate") };
	const Sprite *acceptable[2] = {
			SpriteSet::Get("ui/sort unacceptable include"), SpriteSet::Get("ui/sort unacceptable separate") };
	const Sprite *sortIcon[4] = {
			SpriteSet::Get("ui/sort abc"), SpriteSet::Get("ui/sort pay"),
			SpriteSet::Get("ui/sort speed"), SpriteSet::Get("ui/sort convenient") };
	const Sprite *arrow[2] = {
			SpriteSet::Get("ui/sort descending"), SpriteSet::Get("ui/sort ascending") };

	// Draw header clipped to [clipTop, clipBottom].
	if(pos.Y() + 16. >= clipTop && pos.Y() <= clipBottom)
	{
		ScissorGuard headerScissor(pos.X() - 10., clipTop, pos.X() + size.X() - 8., clipBottom);
		// Draw Sorting Columns (shifted left with 32px pitch so 4th arrow is fully inside panel & thumb-friendly)
		if(entries && sorter)
		{
			SpriteShader::Draw(arrow[player.ShouldSortAscending()], pos + Point(SIDE_WIDTH - 32., 7.5));

			SpriteShader::Draw(sortIcon[player.GetAvailableSortType()], pos + Point(SIDE_WIDTH - 64., 7.5));

			SpriteShader::Draw(acceptable[player.ShouldSortSeparatePossible()], pos + Point(SIDE_WIDTH - 96., 7.5));

			SpriteShader::Draw(rush[player.ShouldSortSeparateDeadline()], pos + Point(SIDE_WIDTH - 128., 7.5));

			if(hoverSort >= 0)
			{
				Rectangle zone = Rectangle(pos + Point(SIDE_WIDTH - 128. + 32 * hoverSort, 7.5), Point(28., 24.));
				tooltip.SetZone(zone);
				FillShader::Fill(zone, highlight);
			}
		}

		// Panel title
		font.Draw(label, pos, title);
		FillShader::Fill(
			pos + Point(.5 * size.X() - 5., 15.),
			Point(size.X() - 10., 1.),
			separatorLine);
	}

	pos.Y() += 5.;

	return pos;
}



Point MissionPanel::DrawList(const list<Mission> &missionList, Point pos, const list<Mission>::const_iterator &selectIt,
	bool separateDeadlineOrPossible) const
{
	const Font &font = FontSet::Get(14);
	const Color &highlight = *GameData::Colors().Get("faint");
	const Color &unselected = *GameData::Colors().Get("medium");
	const Color &selected = *GameData::Colors().Get("bright");
	const Color &dim = *GameData::Colors().Get("dim");
	const Sprite *fast = SpriteSet::Get("ui/fast forward");
	bool separated = false;

	const bool isLeft = (&missionList == &available);
	const double safeTop = isLeft ? Screen::SafeTopEdge() : Screen::SafeTopRightEdge();
	const double safeBottom = Screen::SafeBottomEdge() - (isLeft ? LEFT_BOTTOM_RESERVE : RIGHT_BOTTOM_RESERVE);

	for(auto it = missionList.begin(); it != missionList.end(); ++it)
	{
		if(!it->IsVisible())
			continue;

		pos.Y() += 20.;
		if(separateDeadlineOrPossible && !separated
				&& ((player.ShouldSortSeparateDeadline() && it->Deadline())
						|| (player.ShouldSortSeparatePossible() && !it->CanAccept(player))))
		{
			pos.Y() += 8.;
			separated = true;
		}
		if(pos.Y() < safeTop + 28. || pos.Y() + 18. > safeBottom)
			continue;

		bool isSelected = it == selectIt;
		if(isSelected)
		{
			Point rectCenter = pos + Point(.5 * SIDE_WIDTH - 5., 8.);
			FillShader::Fill(
				rectCenter,
				Point(SIDE_WIDTH - 10., 20.),
				highlight);
			if(controllerFocus == FOCUS_DETAIL &&
			   (GamepadCursor::Position().X() != rectCenter.X() ||
			    GamepadCursor::Position().Y() != rectCenter.Y()))
				GamepadCursor::SetPosition(rectCenter);
		}

		if(it->Deadline())
			SpriteShader::Draw(fast, pos + Point(-4., 8.));

		const Color *color = nullptr;
		bool canAccept = (&missionList == &available ? it->CanAccept(player) : IsSatisfied(*it));
		if(!canAccept)
		{
			const Color *customUnavailable = it->Unavailable();
			if(customUnavailable && customUnavailable->IsLoaded())
				color = customUnavailable;
			else
				color = &dim;
		}
		else if(isSelected)
		{
			const Color *customSelected = it->Selected();
			if(customSelected && customSelected->IsLoaded())
				color = customSelected;
			else
				color = &selected;
		}
		else
		{
			const Color *customUnselected = it->Unselected();
			if(customUnselected && customUnselected->IsLoaded())
				color = customUnselected;
			else
				color = &unselected;
		}

		font.Draw({it->DisplayName(), {SIDE_WIDTH - 11, Truncate::BACK}}, pos, *color);
	}

	return pos;
}



void MissionPanel::DrawMissionInfo()
{
	Information info;

	// The "accept / abort" button text and activation depends on what mission,
	// if any, is selected, and whether missions are available.
	if(CanAccept())
		info.SetCondition("can accept");
	else if(acceptedIt != accepted.end())
		info.SetCondition("can abort");

	if(availableIt != available.end() || acceptedIt != accepted.end())
		info.SetCondition("has description");

	info.SetString("cargo free", Format::SimplePluralization(player.Cargo().Free(), "ton"));
	info.SetString("bunks free", Format::SimplePluralization(player.Cargo().BunksFree(), "bunk"));

	info.SetString("today", player.GetDate().ToString());
	if(PlatformMonetization::IsAvailable() && player.GetPlanet()
		&& player.GetPlanet()->GetPort().HasService(Port::ServicesType::JobBoard)
		&& (player.Cargo().Free() > 0 || player.Cargo().BunksFree() > 0))
		info.SetCondition("has ad service");

	missionInterface->Draw(info, this);
	if(UiAudit::Active() && (availableIt != available.end() || acceptedIt != accepted.end()))
		UiAudit::RecordCard("mission_desc_box", missionInterface->GetBox("description"));

	// If a mission is selected, draw its descriptive text.
	if(availableIt != available.end())
	{
		if(!descriptionVisible)
		{
			AddChild(description);
			descriptionVisible = true;
		}
		description->SetText(availableIt->Description());
	}
	else if(acceptedIt != accepted.end())
	{
		if(!descriptionVisible)
		{
			AddChild(description);
			descriptionVisible = true;
		}
		description->SetText(acceptedIt->Description());
	}
	else if(descriptionVisible)
	{
		RemoveChild(description.get());
		descriptionVisible = false;
	}
}



void MissionPanel::DrawTooltips()
{
	if(hoverSort < 0 || !tooltip.ShouldDraw())
		return;

	// Create the tooltip text.
	if(!tooltip.HasText())
	{
		string text;
		if(hoverSort == 0)
			text = "Filter out missions with a deadline";
		else if(hoverSort == 1)
			text = "Filter out missions that you can't accept";
		else if(hoverSort == 2)
		{
			switch(player.GetAvailableSortType())
			{
				case 0:
					text = "Sort alphabetically";
					break;
				case 1:
					text = "Sort by payment";
					break;
				case 2:
					text = "Sort by distance";
					break;
				case 3:
					text = "Sort by convenience: "
							"Prioritize missions going to a planet or system that is already a destination of one of your missions";
					break;
			}
		}
		else if(hoverSort == 3)
			text = "Sort direction";
		tooltip.SetText(text);
	}

	tooltip.Draw();
}



bool MissionPanel::CanAccept() const
{
	if(availableIt == available.end())
		return false;

	return availableIt->CanAccept(player);
}



void MissionPanel::Accept(bool force)
{
	const Mission &toAccept = *availableIt;
	int cargoToSell = 0;
	if(toAccept.CargoSize())
		cargoToSell = toAccept.CargoSize() - player.Cargo().Free();
	int crewToFire = 0;
	if(toAccept.Passengers())
		crewToFire = toAccept.Passengers() - player.Cargo().BunksFree();
	if(cargoToSell > 0 || crewToFire > 0)
	{
		if(force)
		{
			MakeSpaceAndAccept();
			return;
		}
		ostringstream out;
		if(cargoToSell > 0 && crewToFire > 0)
			out << "You must fire " << crewToFire << " of your flagship's non-essential crew members and sell "
				<< Format::CargoString(cargoToSell, "ordinary commodities") << " to make room for this mission. Continue?";
		else if(crewToFire > 0)
			out << "You must fire " << crewToFire
				<< " of your flagship's non-essential crew members to make room for this mission. Continue?";
		else
			out << "You must sell " << Format::CargoString(cargoToSell, "ordinary commodities")
				<< " to make room for this mission. Continue?";
		GetUI().Push(DialogPanel::CallFunctionIfOk(this, &MissionPanel::MakeSpaceAndAccept, out.str()));
		return;
	}

	++availableIt;
	player.AcceptJob(toAccept, GetUI());

	cycleInvolvedIndex = 0;

	if(available.empty())
		return;

	if(availableIt == available.end())
		--availableIt;

	// Check if any other jobs are available with the same destination. Prefer
	// jobs that also have the same destination planet.
	if(toAccept.Destination())
	{
		const Planet *planet = toAccept.Destination();
		const System *system = planet->GetSystem();
		bool stillLooking = true;

		// Updates availableIt if matching system found, returns true if planet also matches.
		auto SelectNext = [this, planet, system, &stillLooking](const list<Mission>::const_iterator &it) -> bool
		{
			if(it->Destination() && it->Destination()->IsInSystem(system))
			{
				if(it->Destination() == planet)
				{
					availableIt = it;
					return true;
				}
				else if(stillLooking)
				{
					stillLooking = false;
					availableIt = it;
				}
			}
			return false;
		};

		const list<Mission>::const_iterator startHere = availableIt;
		for(auto it = startHere; it != available.end(); ++it)
			if(SelectNext(it))
				return;
		for(auto it = startHere; it != available.begin(); )
			if(SelectNext(--it))
				return;
	}
}



void MissionPanel::MakeSpaceAndAccept()
{
	const Mission &toAccept = *availableIt;
	int cargoToSell = toAccept.CargoSize() - player.Cargo().Free();
	int crewToFire = toAccept.Passengers() - player.Cargo().BunksFree();

	if(crewToFire > 0)
		player.Flagship()->AddCrew(-crewToFire);

	for(const auto &it : player.Cargo().Commodities())
	{
		if(cargoToSell <= 0)
			break;

		int toSell = min(cargoToSell, it.second);
		int64_t price = player.GetSystem()->Trade(it.first);

		int64_t basis = player.GetBasis(it.first, toSell);
		player.AdjustBasis(it.first, -basis);
		player.Cargo().Remove(it.first, toSell);
		player.Accounts().AddCredits(toSell * price);
		cargoToSell -= toSell;
	}

	player.UpdateCargoCapacities();
	Accept();
}



void MissionPanel::AbortMission()
{
	if(acceptedIt != accepted.end())
	{
		const Mission &toAbort = *acceptedIt;
		++acceptedIt;
		player.RemoveMission(Mission::ABORT, toAbort, GetUI());
		if(acceptedIt == accepted.end() && !accepted.empty())
			--acceptedIt;
		if(acceptedIt != accepted.end() && !acceptedIt->IsVisible())
			acceptedIt = accepted.end();
	}
}



int MissionPanel::AcceptedVisible() const
{
	int count = 0;
	for(const Mission &mission : accepted)
		count += mission.IsVisible();
	return count;
}



bool MissionPanel::FindMissionForSystem(const System *system)
{
	if(!system)
		return false;

	acceptedIt = accepted.end();

	for(availableIt = available.begin(); availableIt != available.end(); ++availableIt)
		if(availableIt->Destination()->IsInSystem(system))
			return true;
	for(acceptedIt = accepted.begin(); acceptedIt != accepted.end(); ++acceptedIt)
		if(acceptedIt->IsVisible() && acceptedIt->Destination()->IsInSystem(system))
			return true;

	return false;
}



bool MissionPanel::SelectAnyMission()
{
	if(availableIt == available.end() && acceptedIt == accepted.end())
	{
		// No previous selected mission, so select the first job/mission for any system.
		if(!available.empty())
			availableIt = available.begin();
		else
		{
			acceptedIt = accepted.begin();
			while(acceptedIt != accepted.end() && !acceptedIt->IsVisible())
				++acceptedIt;
		}
		return availableIt != available.end() || acceptedIt != accepted.end();
	}
	return false;
}



void MissionPanel::CycleInvolvedSystems(const Mission &mission)
{
	cycleInvolvedIndex++;

	int index = 0;
	for(const System *waypoint : mission.Waypoints())
		if(++index == cycleInvolvedIndex)
		{
			CenterOnSystem(waypoint);
			return;
		}

	for(const Planet *stopover : mission.Stopovers())
		if(++index == cycleInvolvedIndex)
		{
			CenterOnSystem(stopover->GetSystem());
			return;
		}

	for(const System *mark : mission.MarkedSystems())
		if(++index == cycleInvolvedIndex)
		{
			CenterOnSystem(mark);
			return;
		}

	for(const System *mark : mission.TrackedSystems())
		if(++index == cycleInvolvedIndex)
		{
			CenterOnSystem(mark);
			return;
		}

	cycleInvolvedIndex = 0;
	CenterOnSystem(mission.Destination()->GetSystem());
}

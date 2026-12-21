/* IntelPanel.cpp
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

#include "IntelPanel.h"

#include "Color.h"
#include "ConditionsStore.h"
#include "DataFile.h"
#include "DataNode.h"
#include "Files.h"
#include "GameData.h"
#include "MapDetailPanel.h"
#include "PlayerInfo.h"
#include "Point.h"
#include "Screen.h"
#include "System.h"
#include "UI.h"
#include "image/Sprite.h"
#include "image/SpriteSet.h"
#include "shader/FillShader.h"
#include "shader/SpriteShader.h"
#include "text/Alignment.h"
#include "text/DisplayLabel.h"
#include "text/DisplayText.h"
#include "text/Font.h"
#include "text/FontSet.h"
#include "text/Truncate.h"

#include <algorithm>
#include <filesystem>

using namespace std;

IntelPanel::IntelPanel(PlayerInfo &player)
	: player(player)
{
	LoadGuides();
}



void IntelPanel::LoadGuides()
{
	guides.clear();

	const filesystem::path paths[] = {
		Files::Resources() / "intel_guides.txt",
		Files::Data() / "intel_guides.txt",
		Files::Resources() / "data" / "intel_guides.txt",
		Files::Resources() / "localization" / "zh_ui" / "intel_guides.txt"
	};

	for(const auto &p : paths)
	{
		if(!Files::Exists(p))
			continue;
		DataFile file(p);
		for(const DataNode &node : file)
		{
			if(node.Token(0) != "intel" || node.Size() < 2)
				continue;
			GuideEntry entry;
			entry.title = node.Token(1);
			for(const DataNode &child : node)
			{
				const string &k = child.Token(0);
				if(k == "system" && child.Size() >= 2)
					entry.systemName = child.Token(1);
				else if(k == "unlock" && child.Size() >= 2)
					entry.unlockCondition = child.Token(1);
				else if(k == "progress" && child.Size() >= 2)
					entry.progressCondition = child.Token(1);
				else if(k == "clue" && child.Size() >= 2)
					entry.clue = child.Token(1);
			}
			if(!entry.title.empty())
				guides.push_back(std::move(entry));
		}
		if(!guides.empty())
			return;
	}

	// Built-in fallback matching localization/zh_ui/intel_guides.txt.
	guides = {
		{"自由世界主线", "Kraz", "main plot completed", "chosen sides",
			"前往南境边陲自由世界星港（如卡拉兹），留意太空港内的征募与联络任务。"},
		{"深空星区支线", "Aludra", "Deep: Mystery Cubes 1: done", "Deep: Mystery Cubes 0: offered",
			"航向北境深空星区（米德加德、瓦尔哈拉），可在太空港接取高收益科研委托。"},
		{"海伊族探索", "Ultima Thule", "First Contact: Hai: done", "First Contact: Hai: offered",
			"从人类北境极点星系寻找异常虫洞信号，穿越后可抵达绿意盎然的海伊族疆域。"},
		{"遗民暗域探索", "Terminus", "First Contact: Remnant: done", "First Contact: Remnant: offered",
			"在人类星区东南缘的荒凉星系留意微弱量子信标，突破迷雾后可接触遗民舰队。"},
		{"漫游者与科拉思线索", "Wah Ki", "First Contact: Wanderer: done", "First Contact: Wanderer: offered",
			"跨越北境海伊星域并向东北深空继续跃迁，可探测到漫游者与科拉思的边境航道。"},
		{"红隼原型舰研发线", "Tarazed", "Kestrel Available: offered", "Kestrel Testing: offered",
			"提升战斗评级并前往西南工业星系塔拉泽德太空港，关注船厂原型舰测试委托。"},
		{"人类星区商路起步", "Sol", "visited system: Sol", "visited planet: Earth",
			"从核心人类星区（太阳系周边）起步，利用委托板与低买高卖积累首艘中型货舰资金。"}
	};
}



void IntelPanel::Draw()
{
	DrawBackdrop();
	zones.clear();
	ClearZones();

	const Font &titleFont = FontSet::Get(18);
	const Font &font = FontSet::Get(14);
	const Color &bright = *GameData::Colors().Get("bright");
	const Color &medium = *GameData::Colors().Get("medium");
	const Color &dimText = *GameData::Colors().Get("dim");
	const Color &bg = *GameData::Colors().Get("panel background");
	const Color &rowBg = *GameData::Colors().Get("logbook background");
	const Color &rowAltBg = *GameData::Colors().Get("logbook sidebar");
	const Color &border = *GameData::Colors().Get("panel outline");
	const Color &hairline = *GameData::Colors().Get("logbook line");
	const Color &unlockedColor = *GameData::Colors().Get("flagship highlight");
	const Color &inProgressColor = *GameData::Colors().Get("available job");
	const Sprite *wideBtn = SpriteSet::Get("ui/wide button");

	double panelW = min(920., Screen::Width() - 40.);
	double panelH = min(584., Screen::Height() - 16.);
	Rectangle frame(Point(0., 0.), Point(panelW, panelH));
	FillShader::Fill(frame, bg);
	FillShader::Fill(Point(0., frame.Top()), Point(panelW, 1.), border);
	FillShader::Fill(Point(0., frame.Bottom()), Point(panelW, 1.), border);
	FillShader::Fill(Point(frame.Left(), 0.), Point(1., panelH), border);
	FillShader::Fill(Point(frame.Right(), 0.), Point(1., panelH), border);

	titleFont.Draw("深空情报站（免费 · 主线与异星线索导航）",
		Point(frame.Left() + 20., frame.Top() + 14.), bright);
	font.Draw({"不剧透核心反转 · 仅指引开启星区", {240, Alignment::RIGHT, Truncate::BACK}},
		Point(frame.Right() - 260., frame.Top() + 18.), medium);
	FillShader::Fill(Point(0., frame.Top() + 44.), Point(panelW - 32., 1.), hairline);

	// Footer divider & native close button in bottom-right footer.
	FillShader::Fill(Point(0., frame.Bottom() - 48.), Point(panelW - 32., 1.), hairline);
	auto drawNativeBtn = [&](const Rectangle &rect, const string &label, bool emphasize) {
		if(wideBtn && wideBtn->IsLoaded() && wideBtn->Width() > 20.f && wideBtn->Height() > 20.f)
		{
			float innerW = max(1.f, wideBtn->Width() - 20.f);
			float innerH = max(1.f, wideBtn->Height() - 20.f);
			float zoom = min(static_cast<float>(rect.Width()) / innerW, static_cast<float>(rect.Height()) / innerH);
			SpriteShader::Draw(wideBtn, rect.Center(), zoom);
		}
		else
		{
			const Color btnFill(emphasize ? 0.13f : 0.08f, emphasize ? 0.13f : 0.08f, emphasize ? 0.13f : 0.08f, 1.f);
			FillShader::Fill(rect, btnFill);
			FillShader::Fill(Point(rect.Center().X(), rect.Top()), Point(rect.Width(), 1.), border);
			FillShader::Fill(Point(rect.Center().X(), rect.Bottom()), Point(rect.Width(), 1.), border);
			FillShader::Fill(Point(rect.Left(), rect.Center().Y()), Point(1., rect.Height()), border);
			FillShader::Fill(Point(rect.Right(), rect.Center().Y()), Point(1., rect.Height()), border);
		}
		font.Draw({label, {static_cast<int>(rect.Width() - 8.), Alignment::CENTER}},
			Point(rect.Left() + 4., rect.Center().Y() - 8.), emphasize ? bright : medium);
	};

	Rectangle closeBtn(Point(frame.Right() - 78., frame.Bottom() - 24.), Point(112., 30.));
	drawNativeBtn(closeBtn, "返回", false);
	zones.push_back({closeBtn, "", true});
	AddZone(closeBtn, SDLK_ESCAPE);

	double listTop = frame.Top() + 52.;
	double listBottom = frame.Bottom() - 54.;
	double rowH = 56.;
	double rowGap = 2.;
	double rowW = panelW - 40.;
	double maxScroll = max(0., guides.size() * (rowH + rowGap) - (listBottom - listTop));
	scroll = max(0., min(maxScroll, scroll));

	const auto &conds = player.Conditions();
	for(size_t i = 0; i < guides.size(); ++i)
	{
		const GuideEntry &g = guides[i];
		double cy = listTop + i * (rowH + rowGap) + rowH * 0.5 - scroll;
		if(cy - rowH * 0.5 > listBottom || cy + rowH * 0.5 < listTop)
			continue;

		Rectangle row(Point(0., cy), Point(rowW, rowH));
		FillShader::Fill(row, (i % 2 == 0) ? rowBg : rowAltBg);
		FillShader::Fill(Point(0., row.Bottom()), Point(rowW, 1.), hairline);

		bool unlocked = !g.unlockCondition.empty() && conds.Get(g.unlockCondition) > 0;
		bool inProgress = !unlocked && !g.progressCondition.empty() && conds.Get(g.progressCondition) > 0;
		string statusLabel = unlocked ? "[已解锁]" : (inProgress ? "[进行中]" : "[待探索]");
		const Color &statusColor = unlocked ? unlockedColor
			: (inProgress ? inProgressColor : medium);

		// Subtle left vertical indicator bar for unlocked/in-progress entries.
		if(unlocked || inProgress)
			FillShader::Fill(Point(row.Left() + 1., cy), Point(2., rowH - 8.), statusColor);

		// Status text tag (LogbookPanel/MissionPanel restrained terminal style).
		font.Draw({statusLabel, {66, Alignment::LEFT}},
			Point(row.Left() + 12., row.Top() + 10.), statusColor);

		// Title + localized system name.
		const System *sys = GameData::Systems().Find(g.systemName);
		string sysLabel = sys ? CjkDisplay::ObjectLabel("system", sys->DisplayName()) : g.systemName;
		font.Draw(g.title + "   —  " + sysLabel,
			Point(row.Left() + 82., row.Top() + 10.), bright);

		// Clue line.
		font.Draw({g.clue, {static_cast<int>(rowW - 148.), Alignment::LEFT, Truncate::BACK}},
			Point(row.Left() + 12., row.Top() + 32.), medium);

		// Locate on star map button (native charcoal button).
		Rectangle locBtn(Point(row.Right() - 64., cy), Point(106., 30.));
		drawNativeBtn(locBtn, "星图定位", true);
		zones.push_back({locBtn, g.systemName, false});
		AddZone(locBtn, [this, sysName = g.systemName]() { LocateSystem(sysName); });
	}
}



bool IntelPanel::KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress)
{
	if(key == SDLK_ESCAPE || key == SDLK_AC_BACK || key == 'g')
	{
		GetUI().Pop(this);
		return true;
	}
	else if(key == SDLK_UP)
	{
		scroll = max(0., scroll - 40.);
		return true;
	}
	else if(key == SDLK_DOWN)
	{
		scroll += 40.;
		return true;
	}
	return false;
}



bool IntelPanel::Click(int x, int y, MouseButton button, int clicks)
{
	if(button != MouseButton::LEFT)
		return false;

	Point p(x, y);
	for(const HitZone &z : zones)
	{
		if(!z.rect.Contains(p))
			continue;
		if(z.isClose)
			GetUI().Pop(this);
		else if(!z.systemName.empty())
			LocateSystem(z.systemName);
		return true;
	}
	return true;
}



bool IntelPanel::Drag(double dx, double dy)
{
	scroll = max(0., scroll - dy);
	return true;
}



bool IntelPanel::Scroll(double dx, double dy)
{
	scroll = max(0., scroll - dy * 30.);
	return true;
}



void IntelPanel::LocateSystem(const string &systemName)
{
	const System *sys = GameData::Systems().Find(systemName);
	if(!sys)
		return;
	auto *map = new MapDetailPanel(player, sys);
	GetUI().Push(map);
}

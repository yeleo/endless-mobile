/* ConversationPanel.cpp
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

#include "ConversationPanel.h"

#include "text/Alignment.h"
#ifdef __ANDROID__
#include "AndroidTextInput.h"
#elif defined(__EMSCRIPTEN__)
#include "PlatformTextInput.h"
#endif
#include "audio/Audio.h"
#include "BoardingPanel.h"
#include "text/Clipboard.h"
#include "Color.h"
#include "Command.h"
#include "Conversation.h"
#include "text/DisplayLabel.h"
#include "text/DisplayText.h"
#include "Endpoint.h"
#include "Files.h"
#include "shader/FillShader.h"
#include "text/Font.h"
#include "text/FontSet.h"
#include "text/Format.h"
#include "GameData.h"
#include "Government.h"
#include "InputMode.h"
#include "MapDetailPanel.h"
#include "PlayerInfo.h"
#include "Point.h"
#include "Preferences.h"
#include "Random.h"
#include "Screen.h"
#include "shift.h"
#include "Ship.h"
#include "image/Sprite.h"
#include "image/SpriteLoadManager.h"
#include "image/SpriteSet.h"
#include "shader/SpriteShader.h"
#include "UI.h"
#include "text/Utf8.h"
#include <SDL2/SDL_keyboard.h>

#include <array>
#include <iterator>
#include <ranges>

using namespace std;

namespace {
	// Width of the conversation text.
	const int WIDTH = 540;
	// Margin on either side of the text.
	const int MARGIN = 20;

	const array<const char *, 32> PILOT_SURNAMES = {
		"陆", "沈", "苏", "顾", "叶", "林", "江", "周",
		"陈", "谢", "楚", "裴", "萧", "温", "白", "韩",
		"唐", "宋", "程", "许", "秦", "梁", "卫", "蒋",
		"霍", "穆", "欧阳", "上官", "司马", "南宫", "慕容", "宇文"
	};

	const array<const char *, 40> PILOT_GIVEN_NAMES = {
		"星辞", "天穹", "流光", "凌云", "星澜", "辰光", "远航", "逐风",
		"照夜", "浮生", "寒星", "清辉", "明远", "靖宇", "玄策", "知秋",
		"望舒", "青冥", "长风", "破晓", "微澜", "景行", "星河", "云舟",
		"衡山", "溯光", "灼华", "孤舟", "沧海", "曜灵", "岚风", "曦和",
		"凛", "澈", "羽", "恒", "朔", "砚", "弋", "川"
	};

	const array<const char *, 36> COMPOUND_SURNAMES = {
		"欧阳", "上官", "司马", "诸葛", "慕容", "宇文", "司徒", "皇甫",
		"南宫", "独孤", "轩辕", "长孙", "夏侯", "尉迟", "公孙", "令狐",
		"东方", "西门", "端木", "百里", "呼延", "太史", "司空", "闻人",
		"宗政", "濮阳", "淳于", "单于", "公冶", "申屠", "仲孙", "钟离",
		"拓跋", "夹谷", "梁丘", "赫连"
	};

	bool HasNonAsciiBytes(const string &s)
	{
		for(unsigned char c : s)
			if(c >= 0x80)
				return true;
		return false;
	}

	string TrimWhitespace(const string &s)
	{
		size_t start = 0;
		while(start < s.size() && (s[start] == ' ' || s[start] == '\t' || s[start] == '\r' || s[start] == '\n'))
			++start;
		size_t end = s.size();
		while(end > start && (s[end - 1] == ' ' || s[end - 1] == '\t' || s[end - 1] == '\r' || s[end - 1] == '\n'))
			--end;
		return s.substr(start, end - start);
	}

	string NormalizeSpaces(const string &s)
	{
		string trimmed = TrimWhitespace(s);
		string out;
		out.reserve(trimmed.size());
		bool prevSpace = false;
		for(unsigned char c : trimmed)
		{
			if(c == ' ' || c == '\t' || c == '\r' || c == '\n')
			{
				if(!prevSpace && !out.empty())
				{
					out.push_back(' ');
					prevSpace = true;
				}
			}
			else
			{
				out.push_back(static_cast<char>(c));
				prevSpace = false;
			}
		}
		return out;
	}

	bool HasMeaningfulNameChar(const string &s)
	{
		for(size_t pos = 0; pos < s.size(); )
		{
			char32_t cp = Utf8::DecodeCodePoint(s, pos);
			if(cp == 0xFFFFFFFF || pos == string::npos)
				break;
			if(cp == 0x7F || cp < 0x20)
				continue;
			if(cp >= 0x80 || (cp >= '0' && cp <= '9') || (cp >= 'A' && cp <= 'Z') || (cp >= 'a' && cp <= 'z'))
				return true;
		}
		return false;
	}

	void SplitFullName(const string &raw, string &outFirst, string &outLast)
	{
		string s = NormalizeSpaces(raw);
		// Strip leading/trailing dots to avoid hidden/degenerate filenames like "." or "...".
		while(!s.empty() && s.front() == '.')
			s.erase(s.begin());
		while(!s.empty() && s.back() == '.')
			s.pop_back();
		s = TrimWhitespace(s);
		if(s.empty() || !HasMeaningfulNameChar(s))
		{
			outFirst.clear();
			outLast.clear();
			return;
		}
		// 1. Space-separated (e.g. "Alex Chen", "叶 雷傲", "陆 星 辞").
		size_t sp = s.find(' ');
		if(sp != string::npos)
		{
			string a = TrimWhitespace(s.substr(0, sp));
			string b = TrimWhitespace(s.substr(sp + 1));
			if(HasNonAsciiBytes(s))
			{
				// Remove extra internal spaces in Chinese given name so LoadPanel splits reliably.
				string bClean;
				bClean.reserve(b.size());
				for(char c : b)
					if(c != ' ')
						bClean.push_back(c);
				outLast = a;
				outFirst = bClean.empty() ? a : bClean;
			}
			else
			{
				outFirst = a;
				outLast = b.empty() ? a : b;
			}
			return;
		}
		// 2. Count UTF-8 codepoints.
		vector<size_t> starts;
		for(size_t pos = 0; pos < s.size(); )
		{
			starts.push_back(pos);
			char32_t cp = Utf8::DecodeCodePoint(s, pos);
			if(cp == 0xFFFFFFFF || pos == string::npos)
				break;
		}
		const size_t cpCount = starts.size();
		if(HasNonAsciiBytes(s))
		{
			if(cpCount >= 3)
			{
				string prefix2 = s.substr(0, starts[2]);
				for(const char *cs : COMPOUND_SURNAMES)
				{
					if(prefix2 == cs)
					{
						outLast = prefix2;
						outFirst = s.substr(starts[2]);
						return;
					}
				}
			}
			if(cpCount == 2)
			{
				// If a 2-char input is purely a compound surname (e.g. "欧阳"), keep it whole.
				for(const char *cs : COMPOUND_SURNAMES)
				{
					if(s == cs)
					{
						outLast = s;
						outFirst = s;
						return;
					}
				}
			}
			if(cpCount >= 2)
			{
				outLast = s.substr(0, starts[1]);
				outFirst = s.substr(starts[1]);
				return;
			}
			// Single Chinese character: avoid hardcoding "舰长" which becomes "舰长舰长" in dialogue.
			outLast = s;
			outFirst = s;
			return;
		}
		// Single ASCII token: avoid leaking English "Pilot" into Chinese UI.
		outFirst = s;
		outLast = s;
	}
}



// Constructor.
ConversationPanel::ConversationPanel(PlayerInfo &player, const Conversation &conversation,
	const Mission *caller, const System *system, const shared_ptr<Ship> &ship, bool useTransactions)
	: player(player), caller(caller), useTransactions(useTransactions), conversation(conversation),
	scroll(0.), system(system), ship(ship)
{
	Audio::Pause();
	// These substitutions need to be applied on the fly as each paragraph of
	// text is prepared for display. Some substitutions already in the map
	// should not be overwritten.
	static const array<string, 3> subsToSave = {"<system>", "<date>", "<day>"};
	map<string, string> savedSubs;
	for(const auto &sub : subsToSave)
	{
		const auto it = subs.find(sub);
		if(it != subs.end() && !it->second.empty())
			savedSubs.emplace(*it);
	}
	player.AddPlayerSubstitutions(subs);
	// Restore substitutions that need to be preserved.
	for(auto &it : savedSubs)
		subs[it.first].swap(it.second);
	if(ship)
	{
		subs["<ship>"] = ship->GivenName();
		subs["<model>"] = ship->DisplayModelName();
	}

	// Start a PlayerInfo transaction to prevent saves during the conversation
	// from recording partial results.
	if(useTransactions)
		player.StartTransaction();

	// Begin at the start of the conversation.
	Goto(0);
}



ConversationPanel::~ConversationPanel()
{
	Audio::Resume();
}



void ConversationPanel::SetCallback(function<void(int)> fun)
{
	callback = std::move(fun);
}



void ConversationPanel::Step()
{
	// Load any and deferred scenes that may appear in the conversation.
	// This is done here instead of in the constructor because the constructor
	// does not have access to the UI stack.
	if(!hasLoadedScenes)
	{
		hasLoadedScenes = true;
		for(const Sprite *scene : conversation.Scenes())
			SpriteLoadManager::LoadDeferred(GetUI().AsyncQueue(), scene);
	}
}



// Draw this panel.
void ConversationPanel::Draw()
{
	// Dim out everything outside this panel.
	DrawBackdrop();
	// Ensure a consistent full-screen dark backdrop so underlying panels (e.g.
	// StartConditionsPanel) do not bleed through on ultrawide mobile screens.
	FillShader::Fill(
		Point(0., 0.),
		Point(Screen::Width(), Screen::Height()),
		Color(0.f, 0.f, 0.f, 0.72f));

	// Draw the panel itself. On desktop keep it docked to the left; on ultrawide
	// mobile landscape or touch devices center it horizontally inside safe area.
	const double safeLeft = Screen::SafeLeft();
	const double safeRight = Screen::SafeRight();
	const double safeTop = max(Screen::SafeTop(), Screen::CapsuleAvoidTop());
	const double safeBottom = Screen::SafeBottom();
	const double availW = max(360., Screen::Width() - safeLeft - safeRight);
	const Color &back = *GameData::Colors().Get("conversation background");
	double boxWidth = min(WIDTH + 2. * MARGIN - 10., availW);
	bool isMobileLandscape = InputMode::IsTouch()
		|| (Screen::Height() > 0 && static_cast<double>(Screen::Width()) / Screen::Height() > 1.8);
	double panelLeft = Screen::Left() + safeLeft;
	if(isMobileLandscape && availW > boxWidth)
		panelLeft = Screen::Left() + safeLeft + .5 * (availW - boxWidth);
	FillShader::Fill(
		Point(panelLeft + .5 * boxWidth, 0.),
		Point(boxWidth, Screen::Height()),
		back);

	if(panelLeft > Screen::Left() + 1.)
		FillShader::Fill(
			Point(panelLeft, 0.),
			Point(1., Screen::Height()),
			*GameData::Colors().Get("faint"));
	Panel::DrawEdgeSprite(SpriteSet::Get("ui/right edge"), panelLeft + boxWidth);

	// Get the font and colors we'll need for drawing everything.
	const Font &font = FontSet::Get(Preferences::GetFontSize());
	const Color &selectionColor = *GameData::Colors().Get("faint");
	const Color &dim = *GameData::Colors().Get("dim");
	const Color &gray = *GameData::Colors().Get("medium");
	const Color &bright = *GameData::Colors().Get("bright");
	const Color &dark = *GameData::Colors().Get("dark");

	// Figure out where we should start drawing.
	Point point(
		panelLeft + MARGIN,
		Screen::Top() + safeTop + MARGIN + scroll);
	// Draw all the conversation text up to this point.
	for(const Paragraph &it : text)
		point = it.Draw(point, gray);

	// Draw whatever choices are being presented.
	double bottomExtra = font.Height() + 24.;
	if(node < 0)
	{
		// The conversation has already ended. Draw a "done" button.
		static const string done = "[done]";
		int width = font.Width(done);
		int height = font.Height();
		Point off(panelLeft + boxWidth - MARGIN - width, point.Y());
		font.Draw(done, off, bright);

		// Handle clicks on this button (with generous touch padding).
		AddZone(Rectangle::FromCorner(off - Point(12, 10), Point(width + 24, height + 20)), [this](){ this->Exit(); });
	}
	else if(choices.empty())
	{
		// This conversation node is prompting the player to enter their name.
		// Keep legacy label anchor lines intact for hardcoded_zh.json strict checks.
		const string lastLabel = "姓：";
		const string firstLabel = "名：";
		static const string ok = "[ok]";
		const double textY = point.Y();
		const double boxCenterY = textY + font.Height() * 0.5;
		bottomExtra = 48.;

		if(UseSingleBoxNaming())
		{
			const string nameLabel = "舰长姓名：";
			const string randLabel = "[随机]";
			const double labelW = font.Width(nameLabel) + 6.;
			const double fieldW = min(210., max(150., boxWidth - 260.));
			const double gap = 14.;
			const double randW = max(56., static_cast<double>(font.Width(randLabel)) + 16.);
			const double okBtnW = max(58., static_cast<double>(font.Width(ok)) + 18.);
			const double totalRowW = labelW + fieldW + gap + randW + 10. + okBtnW;
			const double rowLeft = panelLeft + .5 * (boxWidth - totalRowW);

			const double fieldX = rowLeft + labelW;
			const Point fieldSize(fieldW, 28.);
			const Point touchFieldSize(fieldW + 8., 38.);
			const Point fieldCenter(fieldX + fieldW * 0.5, boxCenterY);
			const auto layout = Layout(fieldW - 14., Truncate::FRONT);

			if(flickerTime)
				--flickerTime;
			FillShader::Fill(fieldCenter, fieldSize, (flickerTime % 6 > 3) ? dim : selectionColor);
			FillShader::Fill(Point(fieldCenter.X(), fieldCenter.Y() - fieldSize.Y() * 0.5), Point(fieldW, 1.), bright);
			FillShader::Fill(Point(fieldCenter.X(), fieldCenter.Y() + fieldSize.Y() * 0.5), Point(fieldW, 1.), bright);

			font.Draw(nameLabel, Point(rowLeft, textY), gray);
			if(fullName.empty())
				font.Draw({"点击输入姓名", layout}, Point(fieldX + 8., textY), dim);
			else
				font.Draw({fullName, layout}, Point(fieldX + 8., textY), bright);

			// Cursor indicator.
			const double cursorX = fieldX + 8. + (fullName.empty() ? 0. : font.FormattedWidth({fullName, layout}));
			FillShader::Fill(Point(cursorX, boxCenterY), Point(1., 16.), dim);

			AddZone(Rectangle(fieldCenter, touchFieldSize), [this]() {
				size_t maxSaveLength = Files::MaxFilenameLength(Files::Saves());
				int maxBytes = static_cast<int>(min<size_t>(48, maxSaveLength));
#ifdef __ANDROID__
				AndroidTextInput::Open("请输入舰长姓名", fullName, maxBytes);
#elif defined(__EMSCRIPTEN__)
				PlatformTextInput::Open("请输入舰长姓名", fullName, maxBytes, false);
#else
				SDL_StartTextInput();
#endif
			});

			// [随机] button (inspired by ShipNameDialogPanel).
			const double randCx = fieldX + fieldW + gap + randW * 0.5;
			const Rectangle randRect(Point(randCx, boxCenterY), Point(randW, 28.));
			FillShader::Fill(randRect, dark);
			FillShader::Fill(Point(randCx, randRect.Top()), Point(randW, 1.), dim);
			FillShader::Fill(Point(randCx, randRect.Bottom()), Point(randW, 1.), dim);
			font.Draw({randLabel, {static_cast<int>(randW), Alignment::CENTER}},
				Point(randRect.Left(), textY), bright);
			AddZone(Rectangle(Point(randCx, boxCenterY), Point(randW + 6., 38.)), [this]() {
				this->PickRandomPilotName();
			});

			// [确认] button (highlighted after random or non-empty input).
			const double okCx = randRect.Right() + 10. + okBtnW * 0.5;
			const Rectangle okRect(Point(okCx, boxCenterY), Point(okBtnW, 28.));
			const bool highlightOk = randomNameSelected || !TrimWhitespace(fullName).empty();
			FillShader::Fill(okRect, highlightOk ? selectionColor : dark);
			FillShader::Fill(Point(okCx, okRect.Top()), Point(okBtnW, 1.), highlightOk ? bright : dim);
			FillShader::Fill(Point(okCx, okRect.Bottom()), Point(okBtnW, 1.), highlightOk ? bright : dim);
			font.Draw({ok, {static_cast<int>(okBtnW), Alignment::CENTER}},
				Point(okRect.Left(), textY), highlightOk ? bright : gray);
			AddZone(Rectangle(Point(okCx, boxCenterY), Point(okBtnW + 8., 38.)), [this]() {
				this->SubmitSingleBoxName();
			});
		}
		else
		{
			const double lastLabelW = font.Width(lastLabel) + 8.;
			const double firstLabelW = font.Width(firstLabel) + 8.;
			const double fieldW = 148.;
			const double pairGap = 24.;
			const double okGap = 24.;
			const double okW = font.Width(ok);
			const double totalRowW = lastLabelW + fieldW + pairGap + firstLabelW + fieldW + okGap + okW;
			const double rowLeft = panelLeft + .5 * (boxWidth - totalRowW);

			Point fieldSize(fieldW, 24.);
			Point touchFieldSize(fieldW + 6., 34.);
			bottomExtra = 44.;
			const auto layout = Layout(fieldSize.X() - 12., Truncate::FRONT);

			const double fieldX[2] = {
				rowLeft + lastLabelW,
				rowLeft + lastLabelW + fieldW + pairGap + firstLabelW
			};
			const double labelX[2] = {
				rowLeft,
				rowLeft + lastLabelW + fieldW + pairGap
			};

			for(int side = 0; side < 2; ++side)
			{
				Point center(fieldX[side] + fieldW * 0.5, boxCenterY);
				Point unselected(fieldX[side ? 0 : 1] + fieldW * 0.5, boxCenterY);
				if(side != choice)
				{
					AddZone(Rectangle(center, touchFieldSize), [this, side](){
						this->ClickName(side);
#ifdef __ANDROID__
						size_t maxSaveLength = Files::MaxFilenameLength(Files::Saves());
						const string &currentName = (side ? firstName : lastName);
						const string &otherName = (side ? lastName : firstName);
						int maxBytes = static_cast<int>(maxSaveLength > otherName.size() ? maxSaveLength - otherName.size() : 0);
						AndroidTextInput::Open(side ? "请输入名字" : "请输入姓氏", currentName, maxBytes);
#elif defined(__EMSCRIPTEN__)
						size_t maxSaveLength = Files::MaxFilenameLength(Files::Saves());
						const string &currentName = (side ? firstName : lastName);
						const string &otherName = (side ? lastName : firstName);
						int maxBytes = static_cast<int>(maxSaveLength > otherName.size() ? maxSaveLength - otherName.size() : 0);
						PlatformTextInput::Open(side ? "请输入名字" : "请输入姓氏", currentName, maxBytes, true);
#else
						SDL_StartTextInput();
#endif
					});
					continue;
				}
				else
				{
					AddZone(Rectangle(center, touchFieldSize), [this, side](){
#ifdef __ANDROID__
						size_t maxSaveLength = Files::MaxFilenameLength(Files::Saves());
						const string &currentName = (side ? firstName : lastName);
						const string &otherName = (side ? lastName : firstName);
						int maxBytes = static_cast<int>(maxSaveLength > otherName.size() ? maxSaveLength - otherName.size() : 0);
						AndroidTextInput::Open(side ? "请输入名字" : "请输入姓氏", currentName, maxBytes);
#elif defined(__EMSCRIPTEN__)
						size_t maxSaveLength = Files::MaxFilenameLength(Files::Saves());
						const string &currentName = (side ? firstName : lastName);
						const string &otherName = (side ? lastName : firstName);
						int maxBytes = static_cast<int>(maxSaveLength > otherName.size() ? maxSaveLength - otherName.size() : 0);
						PlatformTextInput::Open(side ? "请输入名字" : "请输入姓氏", currentName, maxBytes, true);
#else
						SDL_StartTextInput();
#endif
					});
				}

				FillShader::Fill(center, fieldSize, (flickerTime % 6 > 3) ? dim : selectionColor);
				if(flickerTime)
					--flickerTime;
				FillShader::Fill(unselected, fieldSize, dark);
				double cursorX = fieldX[side] + 6. + font.FormattedWidth({choice ? firstName : lastName, layout});
				FillShader::Fill(Point(cursorX, boxCenterY), Point(1., 16.), dim);
			}

			font.Draw(lastLabel, Point(labelX[0], textY), dim);
			font.Draw({lastName, layout}, Point(fieldX[0] + 6., textY), choice ? gray : bright);

			font.Draw(firstLabel, Point(labelX[1], textY), dim);
			font.Draw({firstName, layout}, Point(fieldX[1] + 6., textY), choice ? bright : gray);

			int height = font.Height();
			Point off(fieldX[1] + fieldW + okGap, textY);
			font.Draw(ok, off, bright);
			AddZone(Rectangle::FromCorner(off - Point(14, 10), Point(okW + 28, height + 20)), SDLK_RETURN);
		}
	}
	else
	{
		string label = "0:";
		touchChoiceZones.clear();
		int index = 0;
		for(const auto &it : choices)
		{
			++label[0];

			const auto &paragraph = it.first;

			Point center = point + paragraph.Center();
			Point size(WIDTH, paragraph.Height());

			auto zone = Rectangle::FromCorner(point - Point(15., 0.), size + Point(30., 0.));
			// If the mouse is hovering over this choice then we need to highlight it.
			if(isHovering && zone.Contains(hoverPoint))
				choice = index;

			if(index == choice)
				FillShader::Fill(zone.Center(), zone.Dimensions(), selectionColor);
			// Choices on touch are handled by FingerDown/Move/Up so dragging over a choice scrolls cleanly.
			if(!InputMode::IsTouch())
				AddZone(zone, [this, index](){ this->ClickChoice(index); });
			else
				touchChoiceZones.emplace_back(zone, index);

			font.Draw(label, point + Point(-15, 0), dim);
			point = paragraph.Draw(point, conversation.ChoiceIsActive(node, MapChoice(index)) ? bright : dim);

			++index;
		}
	}
	// Store the total height of the text and compute scroll bounds so content
	// fills the screen nicely without leaving a giant empty gap below the input row.
	double contentHeight = (point.Y() - scroll) - (Screen::Top() + safeTop + MARGIN) + bottomExtra;
	double viewHeight = Screen::Height() - safeTop - safeBottom - 2. * MARGIN;
	maxScroll = min(0., viewHeight - contentHeight);
	if(scrollToBottom)
	{
		scroll = maxScroll;
		scrollToBottom = false;
	}
	else if(scroll < maxScroll)
		scroll = maxScroll;

	// Reset the hover flag. If the mouse is still moving than the flag will be set in the next frame.
	isHovering = false;
}



void ConversationPanel::UpdateTextDisplay()
{
	for(auto &paragraph : text)
		paragraph.UpdateTextDisplay();
	for(auto &paragraph : choices | views::keys)
		paragraph.UpdateTextDisplay();
}



// Handle key presses.
bool ConversationPanel::KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress)
{
	UI::UISound sound = UI::UISound::NORMAL;
	// Map popup happens when you press the map key, unless the name text entry
	// fields are currently active. The name text entry fields are active if
	// choices is empty and we aren't at the end of the conversation.
	if(command.Has(Command::MAP) && (!choices.empty() || node < 0))
	{
		sound = UI::UISound::NONE;
		GetUI().Push(new MapDetailPanel(player, system, true));
	}
	if(node < 0)
	{
		// If the conversation has ended, the only possible action is to exit.
		if(isNewPress && (key == SDLK_RETURN || key == SDLK_KP_ENTER || key == 'd'))
		{
			Exit();
			return true;
		}
		return false;
	}
	if(choices.empty())
	{
		if(UseSingleBoxNaming())
		{
			size_t maxSaveLength = min<size_t>(48, Files::MaxFilenameLength(Files::Saves()));
			auto NameCharFilter = [](char32_t ch) -> bool { return ch >= 0x20 && ch != 0x7F && Files::IsValidCharacter(ch) && ch != '~'; };
			if(Clipboard::KeyDown(fullName, key, mod, maxSaveLength, NameCharFilter))
			{
				randomNameSelected = false;
			}
			else if(key >= ' ' && key <= '~' && !(mod & (KMOD_CTRL | KMOD_GUI)))
			{
			}
			else if((key == SDLK_DELETE || key == SDLK_BACKSPACE) && !fullName.empty())
			{
				fullName.erase(Utf8::CodePointStart(fullName, fullName.size() - 1));
				randomNameSelected = false;
			}
			else if(key == SDLK_RETURN || key == SDLK_KP_ENTER)
				SubmitSingleBoxName();
			else
				return false;
			return true;
		}
		// Right now we're asking the player to enter their name.
		string &name = (choice ? firstName : lastName);
		string &otherName = (choice ? lastName : firstName);
		// Allow editing the text. The tab key toggles to the other entry field,
		// as does the return key if the other field is still empty.
		// Names must contain characters valid for use in file names. They also can't include '~', as that is
		// reserved by the game for differentiating between main saves and snapshot saves.
		size_t maxSaveLength = Files::MaxFilenameLength(Files::Saves());
		auto NameCharFilter = [](char32_t ch) -> bool { return Files::IsValidCharacter(ch) && ch != '~'; };
		if(Clipboard::KeyDown(name, key, mod, maxSaveLength, NameCharFilter))
		{
			// Input handled by Clipboard.
		}
		else if(key >= ' ' && key <= '~' && !(mod & (KMOD_CTRL | KMOD_GUI)))
		{
			// Printable characters are handled by TextInput.
		}
		else if((key == SDLK_DELETE || key == SDLK_BACKSPACE) && !name.empty())
			name.erase(Utf8::CodePointStart(name, name.size() - 1));
		else if(key == '\t' || ((key == SDLK_RETURN || key == SDLK_KP_ENTER) && otherName.empty()))
		{
			// One of the fields is blank. pop up the keyboard, and try again
			choice = !choice;
#ifdef __ANDROID__
			const string &nextName = (choice ? firstName : lastName);
			const string &nextOther = (choice ? lastName : firstName);
			int nextMaxBytes = static_cast<int>(maxSaveLength > nextOther.size() ? maxSaveLength - nextOther.size() : 0);
			AndroidTextInput::Open(choice ? "请输入名字" : "请输入姓氏", nextName, nextMaxBytes);
#elif defined(__EMSCRIPTEN__)
			const string &nextName = (choice ? firstName : lastName);
			const string &nextOther = (choice ? lastName : firstName);
			int nextMaxBytes = static_cast<int>(maxSaveLength > nextOther.size() ? maxSaveLength - nextOther.size() : 0);
			PlatformTextInput::Open(choice ? "请输入名字" : "请输入姓氏", nextName, nextMaxBytes, true);
#else
			SDL_StartTextInput();
#endif
		}
		else if((key == SDLK_RETURN || key == SDLK_KP_ENTER) && (firstName.empty() || lastName.empty()))
			flickerTime = 18;
		else if((key == SDLK_RETURN || key == SDLK_KP_ENTER) && !firstName.empty() && !lastName.empty())
		{
			// Display the name the player entered.
			string name = "\t\tName: " + CjkDisplay::FormatPilotName(firstName, lastName) + ".\n";
			text.emplace_back(name);

			player.SetName(firstName, lastName);
			subs["<first>"] = player.FirstName();
			subs["<last>"] = player.LastName();

			Goto(node + 1);
			SDL_StopTextInput(); // Hide the keyboard, if it is still there.
		}
		else
			return false;

		return true;
	}

	// Let the player select choices by using the arrow keys and then pressing
	// return, or by pressing a number key.
	if(key == SDLK_UP && choice > 0)
		--choice;
	else if(key == SDLK_DOWN && choice + 1 < static_cast<int>(choices.size()))
		++choice;
	else if((key == SDLK_RETURN || key == SDLK_KP_ENTER) && isNewPress && choice < static_cast<int>(choices.size()))
	{
		if(conversation.ChoiceIsActive(node, MapChoice(choice)))
			Goto(conversation.NextNodeForChoice(node, MapChoice(choice)), choice);
		else
			sound = UI::UISound::FAILURE;
	}
	else if(key >= '1' && key < static_cast<SDL_Keycode>('1' + choices.size()))
	{
		if(conversation.ChoiceIsActive(node, MapChoice(key - '1')))
			Goto(conversation.NextNodeForChoice(node, MapChoice(key - '1')), key - '1');
		else
			sound = UI::UISound::FAILURE;
	}
	else if(key >= SDLK_KP_1 && key < static_cast<SDL_Keycode>(SDLK_KP_1 + choices.size()))
	{
		if(conversation.ChoiceIsActive(node, MapChoice(key - SDLK_KP_1)))
			Goto(conversation.NextNodeForChoice(node, MapChoice(key - SDLK_KP_1)), key - SDLK_KP_1);
		else
			sound = UI::UISound::FAILURE;
	}
	else
		return false;

	UI::PlaySound(sound);
	return true;
}



bool ConversationPanel::TextInput(const string &text)
{
	if(node < 0 || !choices.empty())
		return false;

	if(UseSingleBoxNaming())
	{
		size_t maxSaveLength = Files::MaxFilenameLength(Files::Saves());
		auto NameCharFilter = [](char32_t ch) -> bool { return Files::IsValidCharacter(ch) && ch != '~'; };
		bool modified = false;
		for(size_t pos = 0; pos < text.size(); )
		{
			size_t start = pos;
			char32_t cp = Utf8::DecodeCodePoint(text, pos);
			if(cp == 0xFFFFFFFF || cp < 0x20 || cp == 0x7F)
				continue;
			size_t len = (pos == string::npos ? text.size() : pos) - start;
			if(len == 1 && !NameCharFilter(cp))
			{
				flickerTime = 18;
				continue;
			}
			if(fullName.size() + len <= min<size_t>(48, maxSaveLength))
			{
				fullName.append(text, start, len);
				modified = true;
			}
			else
				flickerTime = 18;
		}
		if(modified)
			randomNameSelected = false;
		return modified || !text.empty();
	}

	string &name = (choice ? firstName : lastName);
	string &otherName = (choice ? lastName : firstName);
	size_t maxSaveLength = Files::MaxFilenameLength(Files::Saves());
	auto NameCharFilter = [](char32_t ch) -> bool { return Files::IsValidCharacter(ch) && ch != '~'; };

	bool modified = false;
	for(size_t pos = 0; pos < text.size(); )
	{
		size_t start = pos;
		char32_t cp = Utf8::DecodeCodePoint(text, pos);
		if(cp == 0xFFFFFFFF || cp < 0x20)
			continue;
		size_t len = (pos == string::npos ? text.size() : pos) - start;
		if(len == 1 && !NameCharFilter(cp))
		{
			flickerTime = 18;
			continue;
		}
		if(name.size() + otherName.size() + len <= maxSaveLength)
		{
			name.append(text, start, len);
			modified = true;
		}
		else
			flickerTime = 18;
	}
	return modified || !text.empty();
}



bool ConversationPanel::ReplaceText(const string &text)
{
	if(node < 0 || !choices.empty())
		return false;

	if(UseSingleBoxNaming())
	{
		fullName.clear();
		randomNameSelected = false;
		if(!text.empty())
			TextInput(text);
		return true;
	}

	string &name = (choice ? firstName : lastName);
	name.clear();
	if(!text.empty())
		TextInput(text);
	return true;
}



// Allow scrolling by click and drag.
bool ConversationPanel::Click(int x, int y, MouseButton button, int clicks)
{
	// Returning true here, so that drag will get called
	return true;
}



bool ConversationPanel::FingerDown(int x, int y, int fid)
{
	if(!InputMode::IsTouch())
		return false;
	const Point pt(x, y);
	for(const auto &[rect, index] : touchChoiceZones)
	{
		if(rect.Contains(pt))
		{
			choiceFingerId = fid;
			pendingTouchChoice = index;
			choiceFingerStart = pt;
			choiceFingerDragged = false;
			choice = index;
			return false; // Let Panel::DoFingerDown still start panelFingerId for Drag!
		}
	}
	return false;
}



bool ConversationPanel::FingerMove(int x, int y, int fid)
{
	if(fid == choiceFingerId)
	{
		if(Point(x, y).Distance(choiceFingerStart) > 10.)
			choiceFingerDragged = true;
	}
	return false;
}



bool ConversationPanel::FingerUp(int x, int y, int fid)
{
	if(fid == choiceFingerId)
	{
		const int idx = pendingTouchChoice;
		const bool dragged = choiceFingerDragged;
		choiceFingerId = -1;
		pendingTouchChoice = -1;
		choiceFingerDragged = false;
		if(!dragged && idx >= 0)
		{
			ClickChoice(idx);
			return true;
		}
	}
	return false;
}



// Allow scrolling by click and drag.
bool ConversationPanel::Drag(double dx, double dy)
{
	scroll = min(0., max(maxScroll, scroll + dy));

	return true;
}



// Handle the scroll wheel.
bool ConversationPanel::Scroll(double dx, double dy)
{
	return Drag(0., dy * Preferences::ScrollSpeed());
}



// Handle selecting choices by hovering with the mouse.
bool ConversationPanel::Hover(int x, int y)
{
	hoverPoint = Point(x, y);
	isHovering = true;
	return true;
}



// The player just selected the given choice.
void ConversationPanel::Goto(int index, int selectedChoice)
{
	const ConditionsStore &conditions = player.Conditions();
	Format::ConditionGetter getter = [&conditions](const string &str, size_t start, size_t length) -> int64_t
	{
		return conditions.Get(str.substr(start, length));
	};

	if(index)
	{
		// Add the chosen option to the text.
		if(selectedChoice >= 0 && selectedChoice < static_cast<int>(choices.size()))
			text.emplace_back(next(choices.begin(), selectedChoice)->first);

		// Scroll to the start of the new text, unless the conversation ended.
		if(index >= 0)
		{
			scroll = -11;
			for(const Paragraph &it : text)
				scroll -= it.Height();
		}
	}

	// We'll need to reload the choices from whatever new node we arrive at.
	choices.clear();
	node = index;
	// Not every conversation node allows a choice. Move forward through the
	// nodes until we encounter one that does, or the conversation ends.
	while(node >= 0 && !conversation.HasAnyChoices(node))
	{
		int choice = 0;

		// Skip empty choices.
		if(conversation.IsChoice(node))
		{
			node = conversation.StepToNextNode(node);
			continue;
		}

		if(conversation.IsBranch(node))
		{
			// Branch nodes change the flow of the conversation based on the
			// player's condition variables rather than player input.
			choice = !conversation.Conditions(node).Test();
		}
		else if(conversation.IsAction(node))
		{
			// Action nodes are able to perform various actions, e.g. changing
			// the player's conditions, granting payments, triggering events,
			// and more. They are not allowed to spawn additional UI elements.
			conversation.GetAction(node).Do(player, nullptr, caller);
		}
		else if(conversation.ShouldDisplayNode(node))
		{
			// This is an ordinary conversation node which should be displayed.
			// Perform any necessary text replacement, and add the text to the display.
			string altered = Format::ExpandConditions(Format::Replace(conversation.Text(node), subs), getter);
			text.emplace_back(altered, conversation.Scene(node), text.empty());
		}
		else
		{
			// This conversation node should not be displayed, so skip its goto.
			node = conversation.StepToNextNode(node);
			continue;
		}

		node = conversation.NextNodeForChoice(node, choice);
	}
	// Display whatever choices are being offered to the player.
	for(int i = 0; i < conversation.Choices(node); ++i)
		if(conversation.ShouldDisplayNode(node, i))
		{
			string altered = Format::ExpandConditions(Format::Replace(conversation.Text(node, i), subs), getter);
			choices.emplace_back(Paragraph(altered), i);
		}
	// This is a safeguard in case of logic errors, to ensure we don't set the player name.
	if(choices.empty() && conversation.Choices(node) != 0)
	{
		node = Endpoint::DECLINE;
	}
	if(node >= 0 && choices.empty())
		scrollToBottom = true;
	this->choice = 0;
}



// Exit this panel and do whatever needs to happen next.
void ConversationPanel::Exit()
{
	// Finish the PlayerInfo transaction so any changes get saved again.
	if(useTransactions)
		player.FinishTransaction();

	GetUI().Pop(this);
	// Some conversations may be offered from an NPC, e.g. an assisting or
	// boarding mission's `on offer`, or from completing a mission's NPC
	// block (e.g. scanning or boarding or killing all required targets).
	if(node == Endpoint::DIE || node == Endpoint::EXPLODE)
		player.Die(node, ship);
	else if(ship)
	{
		// A forced-launch ending (LAUNCH, FLEE, or DEPART) destroys any NPC.
		if(Endpoint::RequiresLaunch(node))
			ship->Destroy();
		// Only show the BoardingPanel for a hostile NPC that is being boarded.
		// (NPC completion conversations can result from non-boarding events.)
		// TODO: Is there a better / more robust boarding check than relative position?
		else if((node != Endpoint::ACCEPT || player.CaptureOverriden(ship)) && ship->GetGovernment()->IsEnemy()
				&& !ship->IsDestroyed() && ship->IsDisabled()
				&& ship->Position().Distance(player.Flagship()->Position()) <= 1.)
			GetUI().Push(new BoardingPanel(player, ship));
	}
	// Call the exit response handler to manage the conversation's effect
	// on the player's missions, or force takeoff from a planet.
	if(callback)
		callback(node);
}



// The player just clicked one of the two name entry text fields.
void ConversationPanel::ClickName(int side)
{
	choice = side;
}



bool ConversationPanel::UseSingleBoxNaming() const
{
	return InputMode::IsTouch() || InputMode::IsMinigameSandbox();
}



void ConversationPanel::PickRandomPilotName()
{
	const string s = PILOT_SURNAMES[Random::Int(PILOT_SURNAMES.size())];
	const string g = PILOT_GIVEN_NAMES[Random::Int(PILOT_GIVEN_NAMES.size())];
	fullName = s + g;
	randomNameSelected = true;
	UI::PlaySound(UI::UISound::NORMAL);
}



void ConversationPanel::SubmitSingleBoxName()
{
	string f, l;
	SplitFullName(fullName, f, l);
	if(f.empty() || l.empty())
	{
		flickerTime = 18;
		UI::PlaySound(UI::UISound::FAILURE);
		return;
	}
	firstName = std::move(f);
	lastName = std::move(l);
	string name = "\t\t姓名：" + CjkDisplay::FormatPilotName(firstName, lastName) + "。\n";
	text.emplace_back(name);
	player.SetName(firstName, lastName);
	subs["<first>"] = player.FirstName();
	subs["<last>"] = player.LastName();
	Goto(node + 1);
	SDL_StopTextInput();
}



// The player just clicked on a conversation choice.
void ConversationPanel::ClickChoice(int index)
{
	if(conversation.ChoiceIsActive(node, MapChoice(index)))
		Goto(conversation.NextNodeForChoice(node, MapChoice(index)), index);
	else
		UI::PlaySound(UI::UISound::FAILURE);
}


// Given an index into the list of displayed choices (i.e. not including
// conditionally-skipped choices), return its "raw index" in the conversation
// (i.e. including conditionally-skipped choices)
int ConversationPanel::MapChoice(int n) const
{
	if(n < 0 || n >= static_cast<int>(choices.size()))
		return 0;
	else
		return next(choices.cbegin(), n)->second;
}



// Paragraph constructor.
ConversationPanel::Paragraph::Paragraph(const string &text, const Sprite *scene, bool isFirst)
	: scene(scene), isFirst(isFirst)
{
	wrap.SetAlignment(Preferences::GetTextAlignment());
	wrap.SetWrapWidth(WIDTH);
	wrap.SetFont(FontSet::Get(Preferences::GetFontSize()));

	wrap.Wrap(text);
}



// Get the height of this paragraph (including any "scene" image).
int ConversationPanel::Paragraph::Height() const
{
	int height = wrap.Height();
	if(scene)
		height += 20 * !isFirst + scene->Height() + 20;
	return height;
}



// Get the center point of this paragraph.
Point ConversationPanel::Paragraph::Center() const
{
	return Point(.5 * WIDTH, .5 * (Height() - wrap.ParagraphBreak()));
}



// Draw this paragraph, and return the point that the next paragraph below it
// should be drawn at.
Point ConversationPanel::Paragraph::Draw(Point point, const Color &color) const
{
	if(scene)
	{
		Point offset(WIDTH / 2, 20 * !isFirst + scene->Height() / 2);
		SpriteShader::Draw(scene, point + offset);
		point.Y() += 20 * !isFirst + scene->Height() + 20;
	}
	wrap.Draw(point, color);
	point.Y() += wrap.Height();
	return point;
}



void ConversationPanel::Paragraph::UpdateTextDisplay()
{
	wrap.SetAlignment(Preferences::GetTextAlignment());
	wrap.SetFont(FontSet::Get(Preferences::GetFontSize()));
	wrap.Rewrap();
}

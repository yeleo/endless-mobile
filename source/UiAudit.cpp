/* UiAudit.cpp
Copyright (c) 2026 by Endless Sky contributors

Endless Sky is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version.

Endless Sky is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details.

You should have received a copy of the GNU General Public License along with
this program. If not, see <https://www.gnu.org/licenses/>.
*/

#include "UiAudit.h"

#include "Color.h"
#include "GameData.h"
#include "Panel.h"
#include "Screen.h"
#include "UI.h"

#ifdef __EMSCRIPTEN__
#include <emscripten.h>
#endif

#include <algorithm>
#include <cctype>
#include <iomanip>
#include <sstream>
#include <typeinfo>
#include <vector>

using namespace std;

namespace {
	struct ButtonEntry {
		string panel;
		string label;
		Rectangle boxRect;
		bool hasText = false;
		Rectangle textRect;
		bool enabled = true;
		string colorRole;
		string source;
	};

	struct CardEntry {
		string panel;
		string id;
		Rectangle rect;
	};

	struct InputEntry {
		string panel;
		string id;
		Rectangle rect;
		string value;
	};

	bool gActive = false;
	string gCurrentPanel;
	function<UI *()> gGetActiveUI;
	vector<ButtonEntry> gButtons;
	vector<CardEntry> gCards;
	vector<InputEntry> gInputs;
	string gLastJson;

	void AppendEscaped(ostringstream &os, const string &s)
	{
		os << '"';
		for(unsigned char c : s)
		{
			switch(c)
			{
				case '"': os << "\\\""; break;
				case '\\': os << "\\\\"; break;
				case '\b': os << "\\b"; break;
				case '\f': os << "\\f"; break;
				case '\n': os << "\\n"; break;
				case '\r': os << "\\r"; break;
				case '\t': os << "\\t"; break;
				default:
					if(c < 0x20)
						os << "\\u" << hex << setw(4) << setfill('0') << static_cast<int>(c) << dec;
					else
						os << static_cast<char>(c);
					break;
			}
		}
		os << '"';
	}

	void AppendRect(ostringstream &os, const Rectangle &r)
	{
		os << "{\"l\":" << r.Left()
		   << ",\"t\":" << r.Top()
		   << ",\"r\":" << r.Right()
		   << ",\"b\":" << r.Bottom()
		   << ",\"w\":" << r.Width()
		   << ",\"h\":" << r.Height()
		   << ",\"cx\":" << r.Center().X()
		   << ",\"cy\":" << r.Center().Y() << '}';
	}

	string DemangleSimple(const char *raw)
	{
		if(!raw || !*raw)
			return "Unknown";
		// Strip leading digits used by Itanium ABI (e.g. "12MissionPanel" -> "MissionPanel").
		const char *p = raw;
		while(*p && isdigit(static_cast<unsigned char>(*p)))
			++p;
		return (*p ? string(p) : string(raw));
	}
}



bool UiAudit::Active() noexcept
{
	return gActive;
}



void UiAudit::SetActiveUIGetter(function<UI *()> getter)
{
	gGetActiveUI = std::move(getter);
}



void UiAudit::SetCurrentPanel(const string &panelName)
{
	gCurrentPanel = panelName;
}



void UiAudit::RecordButton(const string &label, const Rectangle &boxRect,
	bool hasText, const Rectangle &textRect, bool enabled, const string &colorRole,
	const string &source)
{
	if(!gActive)
		return;
	gButtons.push_back({gCurrentPanel, label, boxRect, hasText, textRect, enabled, colorRole, source});
}



void UiAudit::RecordCard(const string &id, const Rectangle &rect)
{
	if(!gActive)
		return;
	gCards.push_back({gCurrentPanel, id, rect});
}



void UiAudit::RecordInput(const string &id, const Rectangle &rect, const string &value)
{
	if(!gActive)
		return;
	gInputs.push_back({gCurrentPanel, id, rect, value});
}



string UiAudit::ColorRole(const Color *color)
{
	if(!color)
		return "none";
	static const char *const ROLES[] = {
		"hover", "active", "inactive", "bright", "medium", "dim", "faint"
	};
	for(const char *role : ROLES)
	{
		const Color *c = GameData::Colors().Get(role);
		if(c == color)
			return role;
	}
	// Fallback: compare RGB components within tiny epsilon.
	const float *rgb = color->Get();
	for(const char *role : ROLES)
	{
		const Color *c = GameData::Colors().Get(role);
		if(!c)
			continue;
		const float *crgb = c->Get();
		if(abs(rgb[0] - crgb[0]) < 0.01f && abs(rgb[1] - crgb[1]) < 0.01f && abs(rgb[2] - crgb[2]) < 0.01f)
			return role;
	}
	return "custom";
}



string UiAudit::PanelName(const Panel *panel)
{
	if(!panel)
		return "null";
	return DemangleSimple(typeid(*panel).name());
}



const char *UiAudit::DumpCurrent()
{
	gButtons.clear();
	gCards.clear();
	gInputs.clear();
	gCurrentPanel.clear();

	UI *ui = gGetActiveUI ? gGetActiveUI() : nullptr;
	vector<string> stackNames;
	string topPanel = "none";
	bool topTrapsAll = false;
	if(ui)
	{
		for(const auto &p : ui->Stack())
			stackNames.push_back(PanelName(p.get()));
		if(auto top = ui->Top())
		{
			topPanel = PanelName(top.get());
			topTrapsAll = top->TrapAllEvents();
		}
		gActive = true;
		ui->DrawAll();
		gActive = false;
		gCurrentPanel.clear();
	}

	const double uiW = Screen::Width();
	const double uiH = Screen::Height();
	const double rawW = Screen::RawWidth();
	const double rawH = Screen::RawHeight();
	const double sx = (rawW > 0.) ? (uiW / rawW) : 1.;
	const double sy = (rawH > 0.) ? (uiH / rawH) : 1.;
	const double capAvoidTop = Screen::CapsuleAvoidTop();
	const double capWidthUi = 148. * sx; // matches real WeChat capsule + gamepad avoid width
	const double capLeft = (capAvoidTop > 0.) ? (Screen::Right() - capWidthUi) : Screen::Right();
	const double capBottom = (capAvoidTop > 0.) ? (Screen::Top() + capAvoidTop) : Screen::Top();

	ostringstream os;
	os << fixed << setprecision(1);
	os << "{\"viewport\":{\"rawW\":" << rawW
	   << ",\"rawH\":" << rawH
	   << ",\"uiW\":" << uiW
	   << ",\"uiH\":" << uiH
	   << ",\"zoom\":" << Screen::Zoom()
	   << ",\"uiLeft\":" << Screen::Left()
	   << ",\"uiTop\":" << Screen::Top()
	   << ",\"uiRight\":" << Screen::Right()
	   << ",\"uiBottom\":" << Screen::Bottom() << '}';

	os << ",\"safeRect\":{\"left\":" << Screen::SafeLeftEdge()
	   << ",\"top\":" << Screen::SafeTopEdge()
	   << ",\"right\":" << Screen::SafeRightEdge()
	   << ",\"bottom\":" << Screen::SafeBottomEdge()
	   << ",\"topRight\":" << Screen::SafeTopRightEdge()
	   << ",\"width\":" << Screen::SafeWidth()
	   << ",\"height\":" << Screen::SafeHeight() << '}';

	os << ",\"capsuleRect\":{\"l\":" << capLeft
	   << ",\"t\":" << Screen::Top()
	   << ",\"r\":" << Screen::Right()
	   << ",\"b\":" << capBottom << '}';

	os << ",\"homeBarRect\":{\"l\":" << Screen::Left()
	   << ",\"t\":" << Screen::SafeBottomEdge()
	   << ",\"r\":" << Screen::Right()
	   << ",\"b\":" << Screen::Bottom() << '}';

	os << ",\"topPanel\":";
	AppendEscaped(os, topPanel);
	os << ",\"topTrapsAll\":" << (topTrapsAll ? "true" : "false");

	os << ",\"panelStack\":[";
	for(size_t i = 0; i < stackNames.size(); ++i)
	{
		if(i)
			os << ',';
		AppendEscaped(os, stackNames[i]);
	}
	os << ']';

	os << ",\"buttons\":[";
	for(size_t i = 0; i < gButtons.size(); ++i)
	{
		const auto &b = gButtons[i];
		if(i)
			os << ',';
		os << "{\"panel\":";
		AppendEscaped(os, b.panel);
		os << ",\"label\":";
		AppendEscaped(os, b.label);
		os << ",\"boxRect\":";
		AppendRect(os, b.boxRect);
		os << ",\"textRect\":";
		if(b.hasText)
			AppendRect(os, b.textRect);
		else
			os << "null";
		os << ",\"enabled\":" << (b.enabled ? "true" : "false");
		os << ",\"colorRole\":";
		AppendEscaped(os, b.colorRole);
		os << ",\"source\":";
		AppendEscaped(os, b.source);
		os << '}';
	}
	os << ']';

	os << ",\"cards\":[";
	for(size_t i = 0; i < gCards.size(); ++i)
	{
		const auto &c = gCards[i];
		if(i)
			os << ',';
		os << "{\"panel\":";
		AppendEscaped(os, c.panel);
		os << ",\"id\":";
		AppendEscaped(os, c.id);
		os << ",\"rect\":";
		AppendRect(os, c.rect);
		os << '}';
	}
	os << ']';

	os << ",\"inputs\":[";
	for(size_t i = 0; i < gInputs.size(); ++i)
	{
		const auto &in = gInputs[i];
		if(i)
			os << ',';
		os << "{\"panel\":";
		AppendEscaped(os, in.panel);
		os << ",\"id\":";
		AppendEscaped(os, in.id);
		os << ",\"rect\":";
		AppendRect(os, in.rect);
		os << ",\"value\":";
		AppendEscaped(os, in.value);
		os << '}';
	}
	os << "]}";

	gLastJson = os.str();
	return gLastJson.c_str();
}



#ifdef __EMSCRIPTEN__
extern "C" EMSCRIPTEN_KEEPALIVE const char *esDumpUiAudit()
{
	return UiAudit::DumpCurrent();
}
#endif

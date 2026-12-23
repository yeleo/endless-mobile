/* Panel.cpp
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

#include "Panel.h"

#include "Color.h"
#include "Command.h"
#include "DelaunayTriangulation.h"
#include "DialogPanel.h"
#include "shader/FillShader.h"
#include "text/DisplayLabel.h"
#include "text/Format.h"
#include "GameData.h"
#include "GamePad.h"
#include "Point.h"
#include "Preferences.h"
#include "Screen.h"
#include "image/Sprite.h"
#include "shader/SpriteShader.h"
#include "UI.h"

#include <cassert>
#include <deque>
#include <vector>

#include <SDL2/SDL.h>

using namespace std;



Panel::Panel() noexcept
{
	// Clear any triggered commands when starting a new panel
	Command::InjectClear();
}



Panel::~Panel()
{
}



// Draw a sprite repeatedly to make a vertical edge.
void Panel::DrawEdgeSprite(const Sprite *edgeSprite, int posX)
{
	if(edgeSprite->Height())
	{
		// If the screen is high enough, the edge sprite should repeat.
		double spriteHeight = edgeSprite->Height();
		Point pos(
			posX + .5 * edgeSprite->Width(),
			Screen::Top() + .5 * spriteHeight);
		for( ; pos.Y() - .5 * spriteHeight < Screen::Bottom(); pos.Y() += spriteHeight)
			SpriteShader::Draw(edgeSprite, pos);
	}
}



// Move the state of this panel forward one game step.
void Panel::Step()
{
	// It is ok for panels to be stateless.
}



// Return true if this is a full-screen panel, so there is no point in
// drawing any of the panels under it.
bool Panel::IsFullScreen() const noexcept
{
	for(auto it = children.rbegin(); it != children.rend(); ++it)
		if ((*it)->IsFullScreen())
			return true;

	return isFullScreen;
}



// Return true if, when this panel is on the stack, no events should be
// passed to any panel under it. By default, all panels do this.
bool Panel::TrapAllEvents() const noexcept
{
	for(auto it = children.rbegin(); it != children.rend(); ++it)
		if ((*it)->IsFullScreen())
			return true;
	return trapAllEvents;
}



// Check if this panel can be "interrupted" to return to the main menu.
bool Panel::IsInterruptible() const noexcept
{
	return isInterruptible;
}



// Clear the list of clickable zones.
void Panel::ClearZones()
{
	zones.clear();
}



// Add a clickable zone to the panel.
void Panel::AddZone(const Rectangle &rect, const function<void()> &fun)
{
	// The most recently added zone will typically correspond to what was drawn
	// most recently, so it should be on top.
	zones.emplace_front(rect, fun);
}



// Add a clickable zone to the panel.
void Panel::AddZone(const Rectangle &rect, const function<void(const Event &)> &fun)
{
	// The most recently added zone will typically correspond to what was drawn
	// most recently, so it should be on top.
	zones.emplace_front(rect, fun);
}



void Panel::AddZone(const Rectangle &rect, SDL_Keycode key)
{
	AddZone(rect, [this, key](){ this->KeyDown(key, 0, Command(), true); });
}



void Panel::AddZone(const Rectangle &rect, Command command)
{
	zones.emplace_front(rect, command);
}



// Add a clickable zone to the panel.
void Panel::AddZone(const Point &center, float radius, const function<void()> &fun)
{
	// The most recently added zone will typically correspond to what was drawn
	// most recently, so it should be on top.
	zones.emplace_front(center, radius, fun);
}



// Add a clickable zone to the panel.
void Panel::AddZone(const Point &center, float radius, const function<void(const Event &)> &fun)
{
	// The most recently added zone will typically correspond to what was drawn
	// most recently, so it should be on top.
	zones.emplace_front(center, radius, fun);
}



void Panel::AddZone(const Point &center, float radius, SDL_Keycode key)
{
	AddZone(center, radius, [this, key](){ this->KeyDown(key, 0, Command(), true); });
}



void Panel::AddZone(const Point &center, float radius, Command command)
{
	zones.emplace_front(center, radius, command);
}



// Check if a click at the given coordinates triggers a clickable zone. If
// so, apply that zone's action and return true.
bool Panel::ZoneMouseDown(const Point &point, int id)
{
	for(const Zone &zone : zones)
	{
		if(zone.Contains(point))
		{
			// If the panel is in editing mode, make sure it knows that a mouse
			// click has broken it out of that mode, so it doesn't interpret a
			// button press and a text character entered.
			EndEditing();
			zone.MouseDown(point, id);
			return true;
		}
	}
	return false;
}



// Check if a click at the given coordinates triggers a clickable zone. If
// so, apply that zone's action and return true.
bool Panel::ZoneFingerDown(const Point &point, int id)
{
	for(const Zone &zone : zones)
	{
		if(zone.Contains(point))
		{
			// If the panel is in editing mode, make sure it knows that a mouse
			// click has broken it out of that mode, so it doesn't interpret a
			// button press and a text character entered.
			EndEditing();
			zone.FingerDown(point, id);
			return true;
		}
	}
	return false;
}



// Check if a click at the given coordinates are on a zone.
bool Panel::HasZone(const Point &point)
{
	for(const Zone &zone : zones)
	{
		if(zone.Contains(point))
			return true;
	}
	return false;
}



// Panels will by default not allow fast-forward. The ones that do allow
// it will override this (virtual) function and return true.
bool Panel::AllowsFastForward() const noexcept
{
	return false;
}



void Panel::UpdateTooltipActivation()
{
}



void Panel::UpdateTextDisplay()
{
}



bool Panel::SetFocus(bool newFocus)
{
	if(newFocus)
	{
		if(!focus)
		{
			// Remove it from anybody else that might have it in our panel tree.
			// We intentionally do this first because we want the old panel to
			// relinquish control of the keyboard before the new panel accepts it.
			// Otherwise, you might have a panel asking for the keyboard while
			// another panel immediately discards it.
			Panel *p = this;
			while(p->parent)
				p = p->parent;
			p->SetFocus(false);

			focus = OnFocus(true);
			return focus;
		}
		else
		{
			// We already had focus.
			return true;
		}
	}
	else
	{
		if(focus)
			OnFocus(false);
		focus = false;
		for(auto &c : children)
			c->SetFocus(false);
		return true;
	}
}



bool Panel::HasFocus() const
{
	return focus;
}



bool Panel::FocusNext()
{
	vector<Panel *> all;
	int currentFocusIdx = EnumerateTreeAndFindActivePanel(all);

	int idx = currentFocusIdx + 1;
	if(idx >= static_cast<int>(all.size()))
		idx = 0;
	while(currentFocusIdx != idx)
	{
		Panel *p = all[idx];
		if(p->SetFocus(true))
			return true;

		++idx;
		if(idx >= static_cast<int>(all.size()))
		{
			if(currentFocusIdx == -1)
				break;
			idx = 0;
		}
	}

	// If we made it here, no other panel accepted focus. Put it back on
	// whatever panel originally had it.
	if(currentFocusIdx != -1)
		all[idx]->SetFocus(true);

	return false;
}



bool Panel::FocusPrev()
{
	vector<Panel *> all;
	int currentFocusIdx = EnumerateTreeAndFindActivePanel(all);

	int idx = currentFocusIdx - 1;
	if(idx < 0)
		idx = all.size() - 1;
	while(currentFocusIdx != idx)
	{
		Panel *p = all[idx];
		if(p->SetFocus(true))
			return true;

		--idx;
		if(idx < 0)
		{
			if(currentFocusIdx == -1)
				break;
			idx = all.size() - 1;
		}
	}

	// If we made it here, no other panel accepted focus. Put it back on
	// whatever panel originally had it.
	if(currentFocusIdx != -1)
		all[idx]->SetFocus(true);

	return false;
}



int Panel::Modifier()
{
	SDL_Keymod mod = SDL_GetModState();

	int modifier = 1;
	if(mod & KMOD_ALT)
		modifier *= 500;
	if(mod & (KMOD_CTRL | KMOD_GUI))
		modifier *= 20;
	if(mod & KMOD_SHIFT)
		modifier *= 5;

	return modifier;
}



bool Panel::KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress)
{
	return false;
}



bool Panel::Click(int x, int y, MouseButton button, int clicks)
{
	return false;
}



bool Panel::Hover(int x, int y)
{
	return false;
}



bool Panel::Drag(double dx, double dy)
{
	return false;
}



bool Panel::Release(int x, int y, MouseButton button)
{
	return false;
}



bool Panel::Scroll(double dx, double dy)
{
	return false;
}



bool Panel::TextInput(const string &text)
{
	return false;
}



bool Panel::ReplaceText(const string &text)
{
	return false;
}



void Panel::Resize()
{
}



void Panel::SetIsFullScreen(bool set)
{
	isFullScreen = set;
}



void Panel::SetTrapAllEvents(bool set)
{
	trapAllEvents = set;
}



void Panel::SetInterruptible(bool set)
{
	isInterruptible = set;
}



void Panel::DrawBackdrop() const
{
	if(!GetUI().IsTop(this))
		return;

	// Darken everything but the dialog.
	const Color &back = *GameData::Colors().Get("dialog backdrop");
	FillShader::Fill(Point(), Screen::Dimensions(), back);
}



UI &Panel::GetUI() const noexcept
{
	assert((parent || ui) && "Panel::GetUI cannot be called until after the Panel has been pushed onto the UI stack.");
	return parent ? parent->GetUI() : *ui;
}



void Panel::SetUI(UI *ui)
{
	this->ui = ui;
}



bool Panel::DoKey(SDL_Keycode key, Uint16 mod)
{
	return KeyDown(key, mod, Command(), true);
}



bool Panel::DoHelp(const string &name, bool force) const
{
	string preference = "help: " + name;
	if(!force && Preferences::Has(preference))
		return false;

	const string &message = GameData::HelpMessage(name);
	if(message.empty())
		return false;

	Preferences::Set(preference);
	string title = CjkDisplay::Label("help title: " + name);
	if(title == "help title: " + name)
		title = Format::Capitalize(name);
	ui->Push(DialogPanel::Info(title + ":\n\n" + message));

	return true;
}



const vector<shared_ptr<Panel>> &Panel::GetChildren()
{
	return children;
}



void Panel::AddChild(const shared_ptr<Panel> &panel)
{
	childrenToAdd.push_back(panel);
}



void Panel::RemoveChild(const Panel *panel)
{
	childrenToRemove.push_back(panel);
}



void Panel::AddOrRemove()
{
	for(auto &panel : childrenToAdd)
	{
		if(panel)
		{
			panel->parent = this;
			children.emplace_back(std::move(panel));
		}
	}
	childrenToAdd.clear();

	for(auto *panel : childrenToRemove)
	{
		for(auto it = children.begin(); it != children.end(); ++it)
		{
			if(it->get() == panel)
			{
				(*it)->parent = nullptr;
				children.erase(it);
				break;
			}
		}
	}
	childrenToRemove.clear();

	for(auto &child : children)
		child->AddOrRemove();
}



Panel::Zone::Zone(const Rectangle &rect, const function<void()> &fun)
	: Rectangle(rect), fun(fun)
{
}



Panel::Zone::Zone(const Rectangle &rect, const function<void(const Event &)> &fun)
	: Rectangle(rect), funDownEvent(fun)
{
}



void Panel::Zone::Click() const
{
	if(funDownEvent)
	{
		Event e{{}, 0, Event::MOUSE};
		funDownEvent(e);
	}
	else
		fun();
}



Panel::Zone::Zone(const Point &pos, float radius, const function<void()> &fun_down)
	: Rectangle(pos, Point()), fun(fun_down), radius(radius)
{
}



Panel::Zone::Zone(const Point &pos, float radius, const function<void(const Event &)> &fun)
	: Rectangle(pos, Point()), funDownEvent(fun), radius(radius)
{
}



Panel::Zone::Zone(const Rectangle &rect, Command command)
	: Rectangle(rect), command(command), radius(0)
{
	fun = [command]() { Command::InjectOnce(command); };
}



Panel::Zone::Zone(const Point &pos, float radius, Command command)
	: Rectangle(pos, Point()), command(command), radius(radius)
{
	fun = [command]() { Command::InjectOnce(command); };
}



void Panel::Zone::MouseDown(const Point &pos, int id) const
{
	if(funDownEvent)
	{
		Event e{pos, id, Event::MOUSE};
		funDownEvent(e);
	}
	else
		fun();
}



void Panel::Zone::FingerDown(const Point &pos, int id) const
{
	if(funDownEvent)
	{
		Event e{pos, id, Event::TOUCH};
		funDownEvent(e);
	}
	else
		fun();
}



void Panel::Zone::ButtonDown(int id) const
{
	if(funDownEvent)
	{
		Event e{Center(), id, Event::BUTTON};
		funDownEvent(e);
	}
	else
		fun();
}



void Panel::Zone::AxisDown(int id) const
{
	if(funDownEvent)
	{
		Event e{Center(), id, Event::AXIS};
		funDownEvent(e);
	}
	else
		fun();
}



bool Panel::Zone::Contains(const Point &p) const
{
	if(radius)
		return Center().DistanceSquared(p) < radius * radius;
	else
		return Rectangle::Contains(p);
}



bool Panel::DoKeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress)
{
	// If a child has focus, don't let anybody else see the keystroke.
	for(auto &c : children)
	{
		if(c->HasFocus())
			return c->KeyDown(key, mod, command, isNewPress);
	}

	return KeyDown(key, mod, command, isNewPress);
}



bool Panel::DoClick(int x, int y, MouseButton button, int clicks)
{
	return EventVisit(&Panel::Click, x, y, button, clicks);
}



bool Panel::DoHover(int x, int y)
{
	return EventVisit(&Panel::Hover, x, y);
}



bool Panel::DoDrag(double dx, double dy)
{
	return EventVisit(&Panel::Drag, dx, dy);
}



bool Panel::DoRelease(int x, int y, MouseButton button)
{
	return EventVisit(&Panel::Release, x, y, button);
}



bool Panel::DoScroll(double dx, double dy)
{
	return EventVisit(&Panel::Scroll, dx, dy);
}



bool Panel::DoTextInput(const string &text)
{
	// If a child has focus, don't let anybody else see the text.
	for(auto &c : children)
	{
		if(c->HasFocus())
			return c->TextInput(text);
	}
	return TextInput(text);
}



bool Panel::DoReplaceText(const string &text)
{
	for(auto &c : children)
	{
		if(c->HasFocus())
			return c->ReplaceText(text);
	}
	return ReplaceText(text);
}



namespace {
	constexpr double TOUCH_DRAG_SLOP = 10.;
}



bool Panel::DoFingerDown(int x, int y, int fid, int clicks)
{
	// Order:
	//   0. Children first.
	//   1. Immediate zones (combat Command buttons & radial/hold controls): 0ms latency.
	//   2. Finger down events (game controls / pinch zoom).
	//   3. Deferred touch slop disambiguation for normal UI zones (collapsibles,
	//      checkboxes, buttons) and scrollable panels (SupportsTouchDragScroll()).
	//   4. Legacy fallback: Hover + Click immediately for non-scrolling panels without zones.
	for(auto it = children.rbegin(); it != children.rend(); ++it)
		if((*it)->DoFingerDown(x, y, fid, clicks))
			return true;

	const Point pt(x, y);
	bool hitImmediate = false;
	bool hitDeferred = false;
	for(const Zone &zone : zones)
	{
		if(zone.Contains(pt))
		{
			if(zone.IsImmediate())
				hitImmediate = true;
			else
				hitDeferred = true;
			break;
		}
	}
	if(hitImmediate && ZoneFingerDown(pt, fid))
	{
		zoneFingerId = fid;
		return true;
	}
	if(FingerDown(x, y, fid))
		return true;
	if(hitDeferred || SupportsTouchDragScroll())
	{
		Hover(x, y);
		pendingFingerId = fid;
		fingerDownPos = pt;
		fingerDownClicks = clicks;
		fingerCrossedSlop = false;
		fingerHadDeferredZone = hitDeferred;
		return true;
	}
	Hover(x, y);
	if(DoClick(x, y, MouseButton::LEFT, clicks))
	{
		panelFingerId = fid;
		return true;
	}
	return false;
}



bool Panel::DoFingerMove(int x, int y, double dx, double dy, int fid)
{
	// Order:
	//   0. Children
	//   1. FingerMove events (game controls / pinch zoom)
	//   2. Pending touch slop check -> promote to Drag once moved >= TOUCH_DRAG_SLOP
	//   3. Drag (ui events)
	for(auto it = children.rbegin(); it != children.rend(); ++it)
		if((*it)->DoFingerMove(x, y, dx, dy, fid))
			return true;

	if(FingerMove(x, y, fid))
		return true;
	if(fid == pendingFingerId)
	{
		if(!fingerCrossedSlop)
		{
			const Point cur(x, y);
			if(cur.Distance(fingerDownPos) >= TOUCH_DRAG_SLOP)
			{
				fingerCrossedSlop = true;
				fingerHadDeferredZone = false;
				return Drag(cur.X() - fingerDownPos.X(), cur.Y() - fingerDownPos.Y());
			}
			return true;
		}
		return Drag(dx, dy);
	}
	if(fid == panelFingerId)
		return Drag(dx, dy);
	return false;
}



bool Panel::DoFingerUp(int x, int y, int fid)
{
	// Order:
	//   0. Children
	//   1. Immediate zones
	//   2. FingerUp events (game controls / pinch zoom / custom choice touch)
	//   3. Pending touch slop completion (tap vs drag release)
	//   4. Legacy panel drag release
	for(auto it = children.rbegin(); it != children.rend(); ++it)
		if((*it)->DoFingerUp(x, y, fid))
			return true;

	if(fid == zoneFingerId)
	{
		zoneFingerId = -1;
		if(HasZone(Point(x, y)))
			return true;
	}
	if(fid == pendingFingerId)
	{
		const bool dragged = fingerCrossedSlop;
		const bool hadDeferred = fingerHadDeferredZone;
		const Point downPos = fingerDownPos;
		const int downClicks = fingerDownClicks;
		pendingFingerId = -1;
		fingerCrossedSlop = false;
		fingerHadDeferredZone = false;

		if(FingerUp(x, y, fid))
			return true;
		if(dragged)
			return Release(x, y, MouseButton::LEFT);
		if(hadDeferred)
		{
			if(ZoneFingerDown(Point(x, y), fid) || ZoneFingerDown(downPos, fid))
				return true;
		}
		DoClick(static_cast<int>(downPos.X()), static_cast<int>(downPos.Y()), MouseButton::LEFT, downClicks);
		return DoRelease(x, y, MouseButton::LEFT);
	}
	if(FingerUp(x, y, fid))
		return true;
	if(fid == panelFingerId)
	{
		panelFingerId = -1;
		return Release(x, y, MouseButton::LEFT);
	}
	return false;
}



void Panel::ClearFingerState()
{
	zoneFingerId = -1;
	panelFingerId = -1;
	pendingFingerId = -1;
	fingerCrossedSlop = false;
	fingerHadDeferredZone = false;
	for(auto &child : children)
		if(child)
			child->ClearFingerState();
}



bool Panel::DoGesture(Gesture::GestureEnum gesture)
{
	return EventVisit(&Panel::Gesture, gesture);
}



bool Panel::DoControllersChanged()
{
	return EventVisit(&Panel::ControllersChanged);
}



bool Panel::DoControllerButtonDown(SDL_GameControllerButton button)
{
	return EventVisit(&Panel::ControllerButtonDown, button);
}



bool Panel::DoControllerButtonUp(SDL_GameControllerButton button)
{
	return EventVisit(&Panel::ControllerButtonUp, button);
}



bool Panel::DoControllerAxis(SDL_GameControllerAxis axis, int position)
{
	return EventVisit(&Panel::ControllerAxis, axis, position);
}



bool Panel::DoControllerTriggerPressed(SDL_GameControllerAxis axis, bool positive)
{
	return EventVisit(&Panel::ControllerTriggerPressed, axis, positive);
}



bool Panel::DoControllerTriggerReleased(SDL_GameControllerAxis axis, bool positive)
{
	return EventVisit(&Panel::ControllerTriggerReleased, axis, positive);
}



void Panel::DoDraw()
{
	Draw();
	for(auto &child : children)
		child->DoDraw();
}


bool Panel::FingerDown(int x, int y, int fid)
{
	return false;
}



bool Panel::FingerMove(int x, int y, int fid)
{
	return false;
}



bool Panel::FingerUp(int x, int y, int fid)
{
	return false;
}



bool Panel::Gesture(Gesture::GestureEnum gesture)
{
	return false;
}



bool Panel::ControllersChanged()
{
	return false;
}



bool Panel::ControllerButtonDown(SDL_GameControllerButton button)
{
	return false;
}



bool Panel::ControllerButtonUp(SDL_GameControllerButton button)
{
	return false;
}



bool Panel::ControllerAxis(SDL_GameControllerAxis axis, int position)
{
	return false;
}



bool Panel::ControllerTriggerPressed(SDL_GameControllerAxis axis, bool positive)
{
	return false;
}



bool Panel::ControllerTriggerReleased(SDL_GameControllerAxis axis, bool positive)
{
	return false;
}



void Panel::DoResize()
{
	Resize();
	for(auto &child : children)
		child->DoResize();
}



void Panel::DoUpdateTextDisplay()
{
	UpdateTextDisplay();
	for(auto &child : children)
		child->DoUpdateTextDisplay();
}



int Panel::EnumerateTreeAndFindActivePanel(vector<Panel *> &descendants)
{
	int currentFocusIdx = -1;
	deque<Panel *> q;
	Panel *p = this;
	while(p->parent)
		p = p->parent;
	q.push_back(p);

	while(!q.empty())
	{
		Panel *p = q.front();
		if(p->HasFocus())
			currentFocusIdx = descendants.size();
		descendants.push_back(p);
		q.pop_front();

		for(auto &c : p->children)
			q.push_back(c.get());
	}
	return currentFocusIdx;
}
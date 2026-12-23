/* Screen.cpp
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

#include "Screen.h"

#include "CustomEvents.h"

#ifdef __EMSCRIPTEN__
#include <emscripten.h>
#endif

#include <algorithm>

using namespace std;

namespace {
	int RAW_WIDTH = 0;
	int RAW_HEIGHT = 0;
	int WIDTH = 0;
	int HEIGHT = 0;
#ifndef __ANDROID__
	int USER_ZOOM = 100;
#else
	int USER_ZOOM = 200; // for android, default to maximum zoom, instead of minimum
#endif
	int EFFECTIVE_ZOOM = 100;

#ifdef __EMSCRIPTEN__
	double SAFE_WIN_W = 0.;
	double SAFE_WIN_H = 0.;
	double SAFE_RAW_LEFT = 0.;
	double SAFE_RAW_RIGHT = 0.;
	double SAFE_RAW_TOP = 0.;
	double SAFE_RAW_BOTTOM = 0.;
	double SAFE_RAW_CAP_TOP = 0.;
	double SAFE_LEFT = 0.;
	double SAFE_RIGHT = 0.;
	double SAFE_TOP = 0.;
	double SAFE_BOTTOM = 0.;
	double SAFE_CAP_TOP = 0.;

	void RecalcSafeArea()
	{
		if(SAFE_WIN_W > 0. && WIDTH > 0)
		{
			const double sx = static_cast<double>(WIDTH) / SAFE_WIN_W;
			SAFE_LEFT = SAFE_RAW_LEFT > 0. ? SAFE_RAW_LEFT * sx : 0.;
			SAFE_RIGHT = SAFE_RAW_RIGHT > 0. ? SAFE_RAW_RIGHT * sx : 0.;
		}
		else
		{
			SAFE_LEFT = 0.;
			SAFE_RIGHT = 0.;
		}
		if(SAFE_WIN_H > 0. && HEIGHT > 0)
		{
			const double sy = static_cast<double>(HEIGHT) / SAFE_WIN_H;
			SAFE_TOP = SAFE_RAW_TOP > 0. ? SAFE_RAW_TOP * sy : 0.;
			SAFE_BOTTOM = SAFE_RAW_BOTTOM > 0. ? SAFE_RAW_BOTTOM * sy : 0.;
			SAFE_CAP_TOP = SAFE_RAW_CAP_TOP > 0. ? SAFE_RAW_CAP_TOP * sy : 0.;
		}
		else
		{
			SAFE_TOP = 0.;
			SAFE_BOTTOM = 0.;
			SAFE_CAP_TOP = 0.;
		}
	}
#endif
}



Screen::ScreenDimensionsGuard::ScreenDimensionsGuard(int width, int height)
	: valid(true), oldWidth(WIDTH), oldHeight(HEIGHT)
{
	WIDTH = width;
	HEIGHT = height;
}



Screen::ScreenDimensionsGuard::~ScreenDimensionsGuard()
{
	Deactivate();
}



void Screen::ScreenDimensionsGuard::Deactivate()
{
	if(!valid)
		return;

	WIDTH = oldWidth;
	HEIGHT = oldHeight;
	valid = false;
}



void Screen::SetRaw(int width, int height, bool noResizeEvent)
{
	RAW_WIDTH = width;
	RAW_HEIGHT = height;
	SetZoom(USER_ZOOM, noResizeEvent);
	RefreshSafeArea();
}



int Screen::UserZoom()
{
	return USER_ZOOM;
}



int Screen::Zoom()
{
	return EFFECTIVE_ZOOM;
}



void Screen::SetZoom(int percent, bool noEvent)
{
	if(!noEvent)
		CustomEvents::SendResize();

	USER_ZOOM = clamp(percent, 50, 200);

	// Make sure the zoom factor is not set too high for the full UI to fit inside SafeRect.
	static const int MIN_SAFE_WIDTH = 1000;
	static const int MIN_SAFE_HEIGHT = 540;
	double rawSafeW = RAW_WIDTH;
	double rawSafeH = RAW_HEIGHT;
#ifdef __EMSCRIPTEN__
	if(SAFE_WIN_W > 0. && RAW_WIDTH > 0)
		rawSafeW = max(1., RAW_WIDTH - (SAFE_RAW_LEFT + SAFE_RAW_RIGHT) * (static_cast<double>(RAW_WIDTH) / SAFE_WIN_W));
	if(SAFE_WIN_H > 0. && RAW_HEIGHT > 0)
		rawSafeH = max(1., RAW_HEIGHT - (SAFE_RAW_TOP + SAFE_RAW_BOTTOM) * (static_cast<double>(RAW_HEIGHT) / SAFE_WIN_H));
#endif
	int minZoomX = static_cast<int>(100. * rawSafeW / MIN_SAFE_WIDTH);
	int minZoomY = static_cast<int>(100. * rawSafeH / MIN_SAFE_HEIGHT);
	int minZoom = min(minZoomX, minZoomY);
	// Clamp to [50%, 200%] and quantize in 5% increments.
	minZoom = clamp(minZoom, 50, 200);
	minZoom -= minZoom % 5;
	EFFECTIVE_ZOOM = min(minZoom, UserZoom());

	WIDTH = RAW_WIDTH * 100 / EFFECTIVE_ZOOM;
	HEIGHT = RAW_HEIGHT * 100 / EFFECTIVE_ZOOM;
#ifdef __EMSCRIPTEN__
	RecalcSafeArea();
#endif
}



Point Screen::Dimensions()
{
	return Point(WIDTH, HEIGHT);
}



int Screen::Width()
{
	return WIDTH;
}



int Screen::Height()
{
	return HEIGHT;
}



int Screen::RawWidth()
{
	return RAW_WIDTH;
}



int Screen::RawHeight()
{
	return RAW_HEIGHT;
}



int Screen::Left()
{
	return WIDTH / -2;
}



int Screen::Top()
{
	return HEIGHT / -2;
}



int Screen::Right()
{
	return WIDTH / 2;
}



int Screen::Bottom()
{
	return HEIGHT / 2;
}



Point Screen::TopLeft()
{
	return Point(-.5 * WIDTH, -.5 * HEIGHT);
}



Point Screen::TopRight()
{
	return Point(.5 * WIDTH, -.5 * HEIGHT);
}



Point Screen::BottomLeft()
{
	return Point(-.5 * WIDTH, .5 * HEIGHT);
}



Point Screen::BottomRight()
{
	return Point(.5 * WIDTH, .5 * HEIGHT);
}



#ifdef __EMSCRIPTEN__
extern "C" EMSCRIPTEN_KEEPALIVE void esSetSafeArea(double winW, double winH,
	double safeL, double safeR, double safeT, double safeB, double capTop)
{
	const double nWinW = winW > 0. ? winW : 0.;
	const double nWinH = winH > 0. ? winH : 0.;
	const double nSafeL = safeL > 0. ? safeL : 0.;
	const double nSafeR = safeR > 0. ? safeR : 0.;
	const double nSafeT = safeT > 0. ? safeT : 0.;
	const double nSafeB = safeB > 0. ? safeB : 0.;
	const double nCapT = capTop > 0. ? capTop : 0.;
	const bool changed = (nWinW != SAFE_WIN_W || nWinH != SAFE_WIN_H
		|| nSafeL != SAFE_RAW_LEFT || nSafeR != SAFE_RAW_RIGHT
		|| nSafeT != SAFE_RAW_TOP || nSafeB != SAFE_RAW_BOTTOM
		|| nCapT != SAFE_RAW_CAP_TOP);
	SAFE_WIN_W = nWinW;
	SAFE_WIN_H = nWinH;
	SAFE_RAW_LEFT = nSafeL;
	SAFE_RAW_RIGHT = nSafeR;
	SAFE_RAW_TOP = nSafeT;
	SAFE_RAW_BOTTOM = nSafeB;
	SAFE_RAW_CAP_TOP = nCapT;
	if(changed && RAW_WIDTH > 0 && RAW_HEIGHT > 0)
		Screen::SetZoom(USER_ZOOM, true);
	else
		RecalcSafeArea();
}
#endif



void Screen::RefreshSafeArea()
{
#ifdef __EMSCRIPTEN__
	EM_ASM({
		var g = (typeof globalThis !== 'undefined') ? globalThis
			: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
		var sa = g && g.__esSafeArea;
		var mod = (typeof Module !== 'undefined') ? Module : (g ? g.Module : null);
		if (!mod || typeof mod._esSetSafeArea !== 'function') return;
		if (!sa) {
			mod._esSetSafeArea(0, 0, 0, 0, 0, 0, 0);
			return;
		}
		mod._esSetSafeArea(
			sa.windowWidth || 0,
			sa.windowHeight || 0,
			sa.safeLeft || 0,
			sa.safeRight || 0,
			sa.safeTop || 0,
			sa.safeBottom || 0,
			sa.capsuleAvoidTop || 0
		);
	});
#endif
}



double Screen::SafeLeft()
{
#ifdef __EMSCRIPTEN__
	return SAFE_LEFT;
#else
	return 0.;
#endif
}



double Screen::SafeRight()
{
#ifdef __EMSCRIPTEN__
	return SAFE_RIGHT;
#else
	return 0.;
#endif
}



double Screen::SafeTop()
{
#ifdef __EMSCRIPTEN__
	return SAFE_TOP;
#else
	return 0.;
#endif
}



double Screen::SafeBottom()
{
#ifdef __EMSCRIPTEN__
	return SAFE_BOTTOM;
#else
	return 0.;
#endif
}



double Screen::CapsuleAvoidTop()
{
#ifdef __EMSCRIPTEN__
	return SAFE_CAP_TOP;
#else
	return 0.;
#endif
}



double Screen::SafeLeftEdge()
{
	return Left() + SafeLeft();
}



double Screen::SafeRightEdge()
{
	return Right() - SafeRight();
}



double Screen::SafeTopEdge()
{
	return Top() + SafeTop();
}



double Screen::SafeBottomEdge()
{
	return Bottom() - SafeBottom();
}



double Screen::SafeTopRightEdge()
{
	return Top() + max(SafeTop(), CapsuleAvoidTop());
}



double Screen::SafeWidth()
{
	return max(0., static_cast<double>(Width()) - SafeLeft() - SafeRight());
}



double Screen::SafeHeight()
{
	return max(0., static_cast<double>(Height()) - SafeTop() - SafeBottom());
}

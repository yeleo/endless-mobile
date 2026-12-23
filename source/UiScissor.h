/* UiScissor.h
Copyright (c) 2026 by Endless Sky Mobile Contributors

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

#include "GameWindow.h"
#include "Rectangle.h"
#include "Screen.h"
#include "opengl.h"

#include <algorithm>
#include <cmath>

namespace UiScissor {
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
			GLint x0 = static_cast<GLint>(std::floor((uiLeft - Screen::Left()) * scaleX));
			GLint x1 = static_cast<GLint>(std::ceil((uiRight - Screen::Left()) * scaleX));
			GLint y0 = static_cast<GLint>(std::floor((Screen::Bottom() - uiBottom) * scaleY));
			GLint y1 = static_cast<GLint>(std::ceil((Screen::Bottom() - uiTop) * scaleY));
			x0 = std::clamp(x0, 0, drawW);
			x1 = std::clamp(x1, 0, drawW);
			y0 = std::clamp(y0, 0, drawH);
			y1 = std::clamp(y1, 0, drawH);
			glEnable(GL_SCISSOR_TEST);
			glScissor(x0, y0, std::max(0, x1 - x0), std::max(0, y1 - y0));
			active = true;
		}

		explicit ScissorGuard(const Rectangle &bounds)
			: ScissorGuard(bounds.Left(), bounds.Top(), bounds.Right(), bounds.Bottom())
		{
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
}

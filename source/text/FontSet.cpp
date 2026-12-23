/* FontSet.cpp
Copyright (c) 2014-2020 by Michael Zahniser

Endless Sky is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version.

Endless Sky is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details.

You should have received a copy of the GNU General Public License along with
this program. If not, see <https://www.gnu.org/licenses/>.
*/

#include "FontSet.h"

#include "Font.h"

#include <map>

using namespace std;

namespace {
	map<int, Font> fonts;
	map<int, Font> boldFonts;
	map<int, vector<filesystem::path>> fontPathMap;
}



void FontSet::Add(const vector<filesystem::path> &paths, int size)
{
	if(!fonts.contains(size))
	{
		fontPathMap[size] = paths;
		fonts[size].Load(paths, size, FontWeight::Regular);
	}
}



const Font &FontSet::Get(int size)
{
	return fonts[size];
}



const Font &FontSet::Get(int size, FontWeight weight)
{
	if(weight == FontWeight::Bold)
		return GetBold(size);
	return Get(size);
}



const Font &FontSet::GetBold(int size)
{
	auto it = boldFonts.find(size);
	if(it != boldFonts.end())
		return it->second;
	auto pit = fontPathMap.find(size);
	if(pit != fontPathMap.end())
	{
		boldFonts[size].Load(pit->second, size, FontWeight::Bold);
		return boldFonts[size];
	}
	return fonts[size];
}
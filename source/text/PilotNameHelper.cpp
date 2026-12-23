/* PilotNameHelper.cpp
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

#include "PilotNameHelper.h"

#include "../Random.h"
#include "Utf8.h"

#include <array>
#include <vector>

using namespace std;

namespace {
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

	string NormalizeSpaces(const string &s)
	{
		string trimmed = PilotNameHelper::TrimWhitespace(s);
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
}



namespace PilotNameHelper {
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



	string RandomPilotName()
	{
		const string s = PILOT_SURNAMES[Random::Int(PILOT_SURNAMES.size())];
		const string g = PILOT_GIVEN_NAMES[Random::Int(PILOT_GIVEN_NAMES.size())];
		return s + g;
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

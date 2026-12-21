/* ShareCodec.cpp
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

#include "ShareCodec.h"

#include "text/DisplayLabel.h"
#include "text/Utf8.h"

#ifdef __EMSCRIPTEN__
#include <emscripten.h>
#endif

#include <algorithm>
#include <cstdio>
#include <sstream>
#include <vector>

using namespace std;

namespace {
	const char BASE64URL[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

	bool g_hasPendingInvite = false;
	SharePayload g_pendingInvite;
	string g_pendingGiftClaim;

	string SanitizeField(string s, size_t maxBytes)
	{
		string out;
		out.reserve(min(s.size(), maxBytes));
		size_t pos = 0;
		while(pos < s.size())
		{
			size_t start = pos;
			char32_t cp = Utf8::DecodeCodePoint(s, pos);
			if(cp == 0xFFFFFFFF || pos == string::npos)
				break;
			if(cp < 0x20 || cp == 0x7F || cp == '|')
			{
				if(out.size() + 1 > maxBytes)
					break;
				out.push_back(' ');
				continue;
			}
			size_t len = pos - start;
			if(out.size() + len > maxBytes)
				break;
			out.append(s, start, len);
		}
		return out;
	}

	bool ParseUintStrict(const string &field, int base, uint32_t &outVal)
	{
		if(field.empty() || field[0] == '-' || field[0] == '+' || isspace(static_cast<unsigned char>(field[0])))
			return false;
		try {
			size_t endIdx = 0;
			unsigned long v = stoul(field, &endIdx, base);
			if(endIdx != field.size())
				return false;
			outVal = static_cast<uint32_t>(v);
			return true;
		} catch(...) {
			return false;
		}
	}

	string Base64UrlEncode(const string &input)
	{
		string out;
		out.reserve(((input.size() + 2) / 3) * 4);
		int val = 0;
		int valb = -6;
		for(unsigned char c : input)
		{
			val = (val << 8) + c;
			valb += 8;
			while(valb >= 0)
			{
				out.push_back(BASE64URL[(val >> valb) & 0x3F]);
				valb -= 6;
			}
		}
		if(valb > -6)
			out.push_back(BASE64URL[((val << 8) >> (valb + 8)) & 0x3F]);
		return out;
	}

	int Base64UrlValue(unsigned char c)
	{
		if(c >= 'A' && c <= 'Z') return c - 'A';
		if(c >= 'a' && c <= 'z') return c - 'a' + 26;
		if(c >= '0' && c <= '9') return c - '0' + 52;
		if(c == '-' || c == '+') return 62;
		if(c == '_' || c == '/') return 63;
		return -1;
	}

	bool Base64UrlDecode(const string &input, string &out)
	{
		out.clear();
		out.reserve((input.size() * 3) / 4);
		int val = 0;
		int valb = -8;
		for(unsigned char c : input)
		{
			if(c == '=')
				break;
			int d = Base64UrlValue(c);
			if(d < 0)
				return false;
			val = (val << 6) + d;
			valb += 6;
			if(valb >= 0)
			{
				out.push_back(static_cast<char>((val >> valb) & 0xFF));
				valb -= 8;
			}
		}
		return !out.empty();
	}

	vector<string> SplitPipe(const string &s)
	{
		vector<string> parts;
		size_t start = 0;
		while(start <= s.size())
		{
			size_t pos = s.find('|', start);
			if(pos == string::npos)
			{
				parts.push_back(s.substr(start));
				break;
			}
			parts.push_back(s.substr(start, pos - start));
			start = pos + 1;
		}
		return parts;
	}
}



string ShareCodec::Encode(const SharePayload &payload)
{
	const string modeTag = (payload.mode == "speedrun" || payload.timeTenths > 0) ? "s" : "t";
	const string ship = SanitizeField(payload.shipName.empty() ? "Sparrow" : payload.shipName, 24);
	const int swizzle = max(0, min(28, payload.swizzle));
	const string captain = SanitizeField(payload.captainName, 18);
	const string gift = SanitizeField(payload.giftId, 12);

	char raw[128];
	int n = snprintf(raw, sizeof(raw), "1|%s|%s|%d|%x|%u|%s|%s",
		modeTag.c_str(), ship.c_str(), swizzle, payload.seed, payload.timeTenths,
		captain.c_str(), gift.c_str());
	if(n <= 0)
		return "";
	return Base64UrlEncode(string(raw, min<size_t>(static_cast<size_t>(n), sizeof(raw) - 1)));
}



bool ShareCodec::Decode(const string &token, SharePayload &out)
{
	if(token.empty() || token.size() > 160)
		return false;
	string raw;
	if(!Base64UrlDecode(token, raw))
		return false;
	vector<string> parts = SplitPipe(raw);
	if(parts.size() < 7 || parts[0] != "1")
		return false;

	SharePayload parsed;
	parsed.version = 1;
	parsed.mode = (parts[1] == "s") ? "speedrun" : "trial";
	parsed.shipName = SanitizeField(parts[2], 24);
	if(parsed.shipName.empty())
		parsed.shipName = "Sparrow";
	uint32_t swVal = 0;
	uint32_t seedVal = 0;
	uint32_t timeVal = 0;
	if(!ParseUintStrict(parts[3], 10, swVal)
		|| !ParseUintStrict(parts[4], 16, seedVal)
		|| !ParseUintStrict(parts[5], 10, timeVal))
		return false;
	parsed.swizzle = static_cast<int>(min<uint32_t>(28, swVal));
	parsed.seed = seedVal;
	parsed.timeTenths = min<uint32_t>(36000, timeVal);
	parsed.captainName = SanitizeField(parts[6], 18);
	if(parts.size() >= 8)
		parsed.giftId = SanitizeField(parts[7], 12);

	out = std::move(parsed);
	return true;
}



string ShareCodec::FormatTenths(uint32_t tenths)
{
	uint32_t totalSec = tenths / 10;
	uint32_t frac = tenths % 10;
	uint32_t minPart = totalSec / 60;
	uint32_t secPart = totalSec % 60;
	char buf[32];
	snprintf(buf, sizeof(buf), "%02u:%02u.%u", minPart, secPart, frac);
	return buf;
}



string ShareCodec::GenerateGiftId(uint32_t seed)
{
	char buf[16];
	uint32_t mixed = (seed ^ 0x9e3779b9u) * 2654435761u;
	snprintf(buf, sizeof(buf), "%08x", mixed);
	return buf;
}



string ShareCodec::BuildShareTitle(const SharePayload &payload)
{
	const string captain = payload.captainName.empty() ? "星际舰长" : payload.captainName;
	const string shipLabel = CjkDisplay::ObjectLabel("ship", payload.shipName);
	if(payload.timeTenths > 0)
		return "舰长" + captain + "以 " + FormatTenths(payload.timeTenths)
			+ " 清剿演习，邀你试驾「" + shipLabel + "」";
	return "舰长" + captain + "邀你试驾涂装旗舰「" + shipLabel + "」";
}



void ShareCodec::ShareChallenge(const SharePayload &payload)
{
	const string token = Encode(payload);
	const string query = "invite=" + token;
	const string title = BuildShareTitle(payload);
#ifdef __EMSCRIPTEN__
	EM_ASM({
		var t = UTF8ToString($0);
		var q = UTF8ToString($1);
		var g = typeof globalThis !== 'undefined' ? globalThis : window;
		if (g && typeof g.__esShareChallenge === 'function') {
			g.__esShareChallenge(t, q, "");
		}
	}, title.c_str(), query.c_str());
#else
	(void)title;
	(void)query;
#endif
}



void ShareCodec::SetPendingInvite(const SharePayload &payload)
{
	g_pendingInvite = payload;
	g_hasPendingInvite = true;
}



bool ShareCodec::HasPendingInvite()
{
	return g_hasPendingInvite;
}



const SharePayload &ShareCodec::PeekPendingInvite()
{
	return g_pendingInvite;
}



SharePayload ShareCodec::ConsumePendingInvite()
{
	g_hasPendingInvite = false;
	return g_pendingInvite;
}



void ShareCodec::ClearPendingInvite()
{
	g_hasPendingInvite = false;
}



void ShareCodec::SetPendingGiftClaim(const string &giftId)
{
	if(!giftId.empty())
		g_pendingGiftClaim = giftId;
}



bool ShareCodec::HasPendingGiftClaim()
{
	return !g_pendingGiftClaim.empty();
}



string ShareCodec::ConsumePendingGiftClaim()
{
	string id = std::move(g_pendingGiftClaim);
	g_pendingGiftClaim.clear();
	return id;
}



#ifdef __EMSCRIPTEN__
extern "C" {
EMSCRIPTEN_KEEPALIVE void esOnShareInviteReceived(const char *token)
{
	if(!token || !token[0])
		return;
	SharePayload payload;
	if(ShareCodec::Decode(token, payload))
		ShareCodec::SetPendingInvite(payload);
}
}
#endif

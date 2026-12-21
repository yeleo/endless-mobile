/* Display-only localization for the Endless Sky CJK data pack. */

#ifndef CJK_DISPLAY_LABEL_H_
#define CJK_DISPLAY_LABEL_H_

#include "Format.h"
#include "../GameData.h"

#include <string>

namespace CjkDisplay {
	inline std::string LookupRaw(const std::string &text)
	{
		std::string translated = GameData::Tooltip("display label: " + text);
		// Tooltip paragraphs append a newline, which is not part of a display label.
		if(!translated.empty() && translated.back() == '\n')
			translated.pop_back();
		return translated;
	}

	inline std::string ObjectLabel(const char *kind, const std::string &text)
	{
		if(text.empty())
			return text;
		std::string translated = GameData::Tooltip(std::string("display name: ") + kind + ": " + text);
		if(!translated.empty() && translated.back() == '\n')
			translated.pop_back();
		return translated.empty() ? text : translated;
	}

	inline std::string ObjectLabel(const char *kind, const std::string &singular, const std::string &plural)
	{
		if(singular.empty())
			return plural;
		std::string translated = GameData::Tooltip(std::string("display name: ") + kind + ": " + singular);
		if(!translated.empty() && translated.back() == '\n')
			translated.pop_back();
		return translated.empty() ? plural : translated;
	}

	inline std::string Label(const std::string &text)
	{
		if(text.empty())
			return text;
		std::string translated = LookupRaw(text);
		if(!translated.empty())
			return translated;

		// Handle depreciated price labels such as "cost (97%):", "sells for (97%):", "empty hull (97%):"
		// without modifying upstream C++ or breaking UniverseObjects::Tooltip prefix matching.
		if(text.size() > 5 && text.compare(text.size() - 3, 3, "%):") == 0)
		{
			size_t openParen = text.rfind(" (");
			if(openParen != std::string::npos && openParen + 2 < text.size() - 3)
			{
				std::string base = LookupRaw(text.substr(0, openParen) + ":");
				if(!base.empty())
				{
					std::string colon = ":";
					if(base.back() == ':')
						base.pop_back();
					else if(base.size() >= 3 && base.compare(base.size() - 3, 3, "\xEF\xBC\x9A") == 0)
					{
						base.erase(base.size() - 3);
						colon = "\xEF\xBC\x9A";
					}
					return base + "\xEF\xBC\x88" + text.substr(openParen + 2, text.size() - openParen - 5) + "%\xEF\xBC\x89" + colon;
				}
			}
		}

		// Handle dynamic "<ammo> capacity" / "<ammo> capacity:" labels.
		const bool endsWithColon = text.size() > 10 && text.compare(text.size() - 10, 10, " capacity:") == 0;
		const bool endsWithCap = !endsWithColon && text.size() > 9 && text.compare(text.size() - 9, 9, " capacity") == 0;
		if(endsWithColon || endsWithCap)
		{
			const size_t suffixLen = endsWithColon ? 10 : 9;
			const std::string prefix = text.substr(0, text.size() - suffixLen);
			std::string ammoName = LookupRaw(prefix);
			if(ammoName.empty())
			{
				ammoName = ObjectLabel("outfit", prefix);
				if(ammoName == prefix)
				{
					std::string titlePrefix = prefix;
					bool newWord = true;
					for(char &ch : titlePrefix)
					{
						if(ch == ' ' || ch == '-')
							newWord = true;
						else if(newWord && ch >= 'a' && ch <= 'z')
						{
							ch = static_cast<char>(ch - 'a' + 'A');
							newWord = false;
						}
						else
							newWord = false;
					}
					std::string titleTranslated = ObjectLabel("outfit", titlePrefix);
					if(titleTranslated != titlePrefix)
						ammoName = titleTranslated;
					else
						ammoName.clear();
				}
			}
			if(!ammoName.empty())
				return ammoName + " \xE5\xBC\xB9\xE8\x88\xB1\xE5\xAE\xB9\xE9\x87\x8F" + (endsWithColon ? "\xEF\xBC\x9A" : "");
		}

		return text;
	}

	inline int SearchObject(const char *kind, const std::string &raw, const std::string &query,
		const std::string &internalName = {})
	{
		int best = internalName.empty() ? -1 : Format::Search(internalName, query);
		if(raw != internalName)
		{
			int rawIndex = Format::Search(raw, query);
			if(rawIndex >= 0 && (best < 0 || rawIndex < best))
				best = rawIndex;
		}
		std::string label = ObjectLabel(kind, raw);
		if(label != raw && label != internalName)
		{
			int labelIndex = Format::Search(label, query);
			if(labelIndex >= 0 && (best < 0 || labelIndex < best))
				best = labelIndex;
		}
		return best;
	}

	inline std::string FormatPilotName(const std::string &first, const std::string &last)
	{
		if(first.empty())
			return last;
		if(last.empty())
			return first;
		if(first == last)
			return first;
		auto hasNonAscii = [](const std::string &s)
		{
			for(unsigned char c : s)
				if(c >= 0x80)
					return true;
			return false;
		};
		if(hasNonAscii(first) || hasNonAscii(last))
			return last + first;
		return first + " " + last;
	}
}

#endif

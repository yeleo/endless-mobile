/* Font.cpp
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

#include "Font.h"

#include "Alignment.h"
#include "../Color.h"
#include "DisplayText.h"
#include "../GameData.h"
#include "../Point.h"
#include "../Preferences.h"
#include "../Screen.h"
#include "TextureAtlas.h"
#include "Truncate.h"
#include "Utf8.h"

#include FT_OUTLINE_H

#include <SDL2/SDL_rwops.h>
#include <SDL2/SDL_timer.h>

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <cstring>

using namespace std;

namespace {
	bool showUnderlines = false;
	const float UNDERLINE_OFFSET = 2.f;

	FT_Library ftLibrary = nullptr;

	void InitFreeType()
	{
		if(!ftLibrary)
			FT_Init_FreeType(&ftLibrary);
	}

	// Read a complete file into memory. The font files are packaged inside the
	// APK on Android, where FreeType cannot open them by path.
	bool ReadWholeFile(const filesystem::path &path, vector<unsigned char> &out)
	{
		SDL_RWops *handle = SDL_RWFromFile(path.generic_string().c_str(), "rb");
		if(!handle)
			return false;

		Sint64 size = SDL_RWsize(handle);
		if(size <= 0)
		{
			SDL_RWclose(handle);
			return false;
		}

		out.resize(static_cast<size_t>(size));
		const Sint64 got = SDL_RWread(handle, out.data(), 1, static_cast<size_t>(size));
		SDL_RWclose(handle);

		if(got != size)
		{
			out.clear();
			return false;
		}
		return true;
	}

	// Static cache so multiple Font instances (e.g. 14px and 18px) share one in-memory font buffer.
	unordered_map<string, shared_ptr<const vector<unsigned char>>> fontDataCache;

	/// Shared VAO and VBO for batched glyph rendering.
	GLuint vao = 0;
	GLuint vbo = 0;

	GLint colorI = 0;
	GLint scaleI = 0;
	GLint vertI = 0;
	GLint texCoordI = 0;

	bool isPrewarming = false;
	uint32_t lazyGlyphMs = 0;
	uint32_t lazyGlyphCount = 0;

	constexpr float OPTICAL_GAP = 2.f;

	inline bool IsOpticalHanzi(char32_t c) noexcept
	{
		return (c >= 0x2E80 && c <= 0x9FFF) || (c >= 0xF900 && c <= 0xFAFF);
	}

	inline bool IsOpticalAsciiAlnum(char32_t c) noexcept
	{
		return (c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z');
	}

	inline bool NeedsOpticalGap(char32_t prev, char32_t cur) noexcept
	{
		return prev != 0 && ((IsOpticalHanzi(prev) && IsOpticalAsciiAlnum(cur))
			|| (IsOpticalAsciiAlnum(prev) && IsOpticalHanzi(cur)));
	}
}



void Font::Load(const vector<filesystem::path> &fontPaths, int size, FontWeight weight)
{
	InitFreeType();

	this->weight = weight;
	// Zero-bloat FreeType outline embolden in 26.6 pixel units at renderScale=2:
	// Regular (+14) prevents OLED dark-bg stroke thinning; Bold (+44) gives crisp headings.
	emboldenStrength = (weight == FontWeight::Bold) ? 44 : 14;

	int renderSize = size * renderScale;

	if(weight == FontWeight::Bold)
		atlas = make_unique<TextureAtlas>(BOLD_ATLAS_WIDTH, BOLD_ATLAS_HEIGHT);
	else
		atlas = make_unique<TextureAtlas>(ATLAS_WIDTH, ATLAS_HEIGHT);

	for(const auto &path : fontPaths)
	{
		const string key = path.generic_string();
		shared_ptr<const vector<unsigned char>> bytesPtr;
		auto cacheIt = fontDataCache.find(key);
		if(cacheIt != fontDataCache.end())
			bytesPtr = cacheIt->second;
		else
		{
			auto loaded = make_shared<vector<unsigned char>>();
			if(!ReadWholeFile(path, *loaded))
				continue;
			bytesPtr = loaded;
			fontDataCache.emplace(key, bytesPtr);
		}

		FT_Face face = nullptr;
		if(FT_New_Memory_Face(ftLibrary, bytesPtr->data(), static_cast<FT_Long>(bytesPtr->size()), 0, &face) || !face)
			continue;
		FT_Set_Pixel_Sizes(face, 0, renderSize);
		faces.push_back(face);
		// Retain shared ownership so the heap buffer outlives the FT_Face.
		fontData.push_back(std::move(bytesPtr));
	}

	if(faces.empty())
		return;

	// Extract metrics from the primary font.
	FT_Face primary = faces[0];
	height = (primary->size->metrics.height >> 6) / renderScale;
	ascender = (primary->size->metrics.ascender >> 6) / renderScale;

	// Measure space width.
	FT_UInt spaceIndex = FT_Get_Char_Index(primary, ' ');
	if(spaceIndex)
	{
		FT_Load_Glyph(primary, spaceIndex, FT_LOAD_RENDER);
		space = max(1, static_cast<int>(round(static_cast<float>(primary->glyph->advance.x) / (64.f * renderScale))));
	}

	widthEllipses = WidthRawString("...");
	SetUpShader();
}



const GlyphCache &Font::GetGlyph(char32_t codepoint) const
{
	static const GlyphCache empty;

	auto it = cache.find(codepoint);
	if(it != cache.end())
		return it->second;

	const uint32_t glyphT0 = isPrewarming ? 0 : SDL_GetTicks();

	// Try each face in the font stack.
	for(auto &face : faces)
	{
		FT_UInt glyphIndex = FT_Get_Char_Index(face, codepoint);
		if(!glyphIndex)
			continue;

		if(FT_Load_Glyph(face, glyphIndex, FT_LOAD_DEFAULT))
			continue;

		FT_GlyphSlot slot = face->glyph;
		if(emboldenStrength > 0 && slot->format == FT_GLYPH_FORMAT_OUTLINE)
		{
			FT_Outline_Embolden(&slot->outline, emboldenStrength);
			slot->advance.x += emboldenStrength;
		}
		if(FT_Render_Glyph(slot, FT_RENDER_MODE_NORMAL))
			continue;

		GlyphCache glyph;
		glyph.advance = static_cast<float>(slot->advance.x) / (64.f * renderScale);
		glyph.bearingX = static_cast<float>(slot->bitmap_left) / renderScale;
		glyph.bearingY = static_cast<float>(slot->bitmap_top) / renderScale;
		glyph.width = static_cast<float>(slot->bitmap.width) / renderScale;
		glyph.height = static_cast<float>(slot->bitmap.rows) / renderScale;
		glyph.bitmapW = slot->bitmap.width;
		glyph.bitmapH = slot->bitmap.rows;
		glyph.isWhitespace = (slot->bitmap.width == 0 || slot->bitmap.rows == 0);

		if(!glyph.isWhitespace && atlas)
		{
			int ax = 0, ay = 0;
			bool allocated = atlas->Allocate(glyph.bitmapW, glyph.bitmapH, &ax, &ay);
			if(!allocated)
			{
				// Atlas full: evict cached glyphs, reset atlas, and retry once.
				cache.clear();
				atlas->Reset();
				allocated = atlas->Allocate(glyph.bitmapW, glyph.bitmapH, &ax, &ay);
			}
			if(allocated)
			{
				atlas->Upload(ax, ay, glyph.bitmapW, glyph.bitmapH, slot->bitmap.buffer);

				float u0 = static_cast<float>(ax) / atlas->Width();
				float v0 = static_cast<float>(ay) / atlas->Height();
				float u1 = static_cast<float>(ax + glyph.bitmapW) / atlas->Width();
				float v1 = static_cast<float>(ay + glyph.bitmapH) / atlas->Height();
				glyph.uvRect[0] = u0;
				glyph.uvRect[1] = v0;
				glyph.uvRect[2] = u1;
				glyph.uvRect[3] = v1;
			}
		}

		cache[codepoint] = glyph;
		if(!isPrewarming)
		{
			lazyGlyphMs += (SDL_GetTicks() - glyphT0);
			++lazyGlyphCount;
		}
		return cache[codepoint];
	}

	return empty;
}



void Font::PrewarmGlyphs(const string &utf8Chars) const
{
	if(faces.empty() || !atlas || utf8Chars.empty())
		return;
	isPrewarming = true;
	size_t pos = 0;
	while(pos < utf8Chars.length())
	{
		char32_t cp = Utf8::DecodeCodePoint(utf8Chars, pos);
		if(cp >= 0x20)
			GetGlyph(cp);
	}
	isPrewarming = false;
}



uint32_t Font::LazyGlyphRasterMs() noexcept
{
	return lazyGlyphMs;
}



uint32_t Font::LazyGlyphRasterCount() noexcept
{
	return lazyGlyphCount;
}



void Font::SetUpShader()
{
	shader = GameData::Shaders().Get("font");

	if(!vbo)
	{
		vertI = shader->Attrib("vert");
		texCoordI = shader->Attrib("texCoordIn");

		glUseProgram(shader->Object());
		glUniform1i(shader->Uniform("tex"), 0);
		glUseProgram(0);

		if(OpenGL::HasVaoSupport())
		{
			glGenVertexArrays(1, &vao);
			glBindVertexArray(vao);
		}

		glGenBuffers(1, &vbo);
		glBindBuffer(GL_ARRAY_BUFFER, vbo);

		if(OpenGL::HasVaoSupport())
		{
			constexpr auto stride = 4 * sizeof(GLfloat);
			glEnableVertexAttribArray(vertI);
			glVertexAttribPointer(vertI, 2, GL_FLOAT, GL_FALSE, stride, nullptr);
			glEnableVertexAttribArray(texCoordI);
			glVertexAttribPointer(texCoordI, 2, GL_FLOAT, GL_FALSE,
				stride, reinterpret_cast<const GLvoid *>(2 * sizeof(GLfloat)));
		}

		glBindBuffer(GL_ARRAY_BUFFER, 0);
		if(OpenGL::HasVaoSupport())
			glBindVertexArray(0);

		colorI = shader->Uniform("color");
		scaleI = shader->Uniform("scale");
	}

	screenWidth = 0;
	screenHeight = 0;
}



void Font::Draw(const DisplayText &text, const Point &point, const Color &color) const
{
	DrawAliased(text, round(point.X()), round(point.Y()), color);
}



void Font::DrawAliased(const DisplayText &text, double x, double y, const Color &color) const
{
	int width = -1;
	const string truncText = TruncateText(text, width);
	const auto &layout = text.GetLayout();
	if(width >= 0)
	{
		if(layout.align == Alignment::CENTER)
			x += (layout.width - width) / 2;
		else if(layout.align == Alignment::RIGHT)
			x += layout.width - width;
	}
	DrawAliased(truncText, x, y, color);
}



void Font::Draw(const string &str, const Point &point, const Color &color) const
{
	DrawAliased(str, round(point.X()), round(point.Y()), color);
}



void Font::DrawAliased(const string &str, double x, double y, const Color &color) const
{
	if(!shader || faces.empty() || str.empty())
		return;

	glUseProgram(shader->Object());
	glBindTexture(GL_TEXTURE_2D, atlas->Texture());
	if(OpenGL::HasVaoSupport())
		glBindVertexArray(vao);
	else
	{
		glBindBuffer(GL_ARRAY_BUFFER, vbo);
		constexpr auto stride = 4 * sizeof(GLfloat);
		glEnableVertexAttribArray(vertI);
		glVertexAttribPointer(vertI, 2, GL_FLOAT, GL_FALSE, stride, nullptr);
		glEnableVertexAttribArray(texCoordI);
		glVertexAttribPointer(texCoordI, 2, GL_FLOAT, GL_FALSE,
			stride, reinterpret_cast<const GLvoid *>(2 * sizeof(GLfloat)));
	}

	glUniform4fv(colorI, 1, color.Get());

	if(Screen::Width() != screenWidth || Screen::Height() != screenHeight)
	{
		screenWidth = Screen::Width();
		screenHeight = Screen::Height();
		scale[0] = 2.f / screenWidth;
		scale[1] = -2.f / screenHeight;
	}
	glUniform2fv(scaleI, 1, scale);

	// Build vertex data for all glyphs. If the atlas overflows and resets mid-string,
	// restart once from pos=0 so all vertices share the same atlas generation.
	static vector<GLfloat> vertices;
	vertices.clear();
	float textX = static_cast<float>(x - 1.);
	float textY = static_cast<float>(y);
	bool underlineChar = false;
	bool doubleUnderlineChar = false;
	char32_t prevChar = 0;
	uint32_t startGen = atlas ? atlas->Generation() : 0;
	bool restarted = false;

	auto RestartIfAtlasReset = [&](size_t &curPos) -> bool {
		if(!atlas || atlas->Generation() == startGen)
			return false;
		startGen = atlas->Generation();
		if(!restarted)
		{
			restarted = true;
			vertices.clear();
			textX = static_cast<float>(x - 1.);
			curPos = 0;
			underlineChar = false;
			doubleUnderlineChar = false;
			prevChar = 0;
			return true;
		}
		return false;
	};

	size_t pos = 0;
	while(pos < str.length())
	{
		char32_t c = Utf8::DecodeCodePoint(str, pos);

		if(c == '_')
		{
			if(underlineChar)
				doubleUnderlineChar = true;
			underlineChar = showUnderlines;
			continue;
		}

		if(c == '\r' || c == '\n')
		{
			prevChar = 0;
			continue;
		}

		// Copy by value so a later GetGlyph('_') resetting cache cannot cause UAF.
		GlyphCache glyph = GetGlyph(c);
		if(RestartIfAtlasReset(pos))
			continue;
		if(glyph.isWhitespace)
		{
			textX += space;
			prevChar = 0;
			continue;
		}

		if(NeedsOpticalGap(prevChar, c))
			textX += OPTICAL_GAP;
		prevChar = c;

		float gx = textX + glyph.bearingX;
		float gy = textY + ascender - glyph.bearingY;
		float gw = static_cast<float>(glyph.bitmapW) / renderScale;
		float gh = static_cast<float>(glyph.bitmapH) / renderScale;

		float u0 = glyph.uvRect[0];
		float v0 = glyph.uvRect[1];
		float u1 = glyph.uvRect[2];
		float v1 = glyph.uvRect[3];

		// Two triangles per glyph.
		vertices.insert(vertices.end(), {gx, gy, u0, v0});
		vertices.insert(vertices.end(), {gx, gy + gh, u0, v1});
		vertices.insert(vertices.end(), {gx + gw, gy, u1, v0});
		vertices.insert(vertices.end(), {gx + gw, gy, u1, v0});
		vertices.insert(vertices.end(), {gx, gy + gh, u0, v1});
		vertices.insert(vertices.end(), {gx + gw, gy + gh, u1, v1});

		// Draw underline if needed.
		if(underlineChar)
		{
			GlyphCache usGlyph = GetGlyph('_');
			if(RestartIfAtlasReset(pos))
				continue;
			if(!usGlyph.isWhitespace)
			{
				float ux = textX + usGlyph.bearingX;
				float uy = textY + ascender - usGlyph.bearingY;
				float uw = static_cast<float>(usGlyph.bitmapW) / renderScale;
				float uh = static_cast<float>(usGlyph.bitmapH) / renderScale;

				float uu0 = usGlyph.uvRect[0];
				float uv0 = usGlyph.uvRect[1];
				float uu1 = usGlyph.uvRect[2];
				float uv1 = usGlyph.uvRect[3];

				vertices.insert(vertices.end(), {ux, uy, uu0, uv0});
				vertices.insert(vertices.end(), {ux, uy + uh, uu0, uv1});
				vertices.insert(vertices.end(), {ux + uw, uy, uu1, uv0});
				vertices.insert(vertices.end(), {ux + uw, uy, uu1, uv0});
				vertices.insert(vertices.end(), {ux, uy + uh, uu0, uv1});
				vertices.insert(vertices.end(), {ux + uw, uy + uh, uu1, uv1});

				if(doubleUnderlineChar)
				{
					float dy = uy + UNDERLINE_OFFSET;
					vertices.insert(vertices.end(), {ux, dy, uu0, uv0});
					vertices.insert(vertices.end(), {ux, dy + uh, uu0, uv1});
					vertices.insert(vertices.end(), {ux + uw, dy, uu1, uv0});
					vertices.insert(vertices.end(), {ux + uw, dy, uu1, uv0});
					vertices.insert(vertices.end(), {ux, dy + uh, uu0, uv1});
					vertices.insert(vertices.end(), {ux + uw, dy + uh, uu1, uv1});
					doubleUnderlineChar = false;
				}
			}
			underlineChar = false;
		}

		textX += glyph.advance;
	}

	// Upload and draw.
	if(!vertices.empty())
	{
		glBindBuffer(GL_ARRAY_BUFFER, vbo);
		glBufferData(GL_ARRAY_BUFFER, vertices.size() * sizeof(GLfloat),
			vertices.data(), GL_STREAM_DRAW);

		if(!OpenGL::HasVaoSupport())
		{
			constexpr auto stride = 4 * sizeof(GLfloat);
			glEnableVertexAttribArray(vertI);
			glVertexAttribPointer(vertI, 2, GL_FLOAT, GL_FALSE, stride, nullptr);
			glEnableVertexAttribArray(texCoordI);
			glVertexAttribPointer(texCoordI, 2, GL_FLOAT, GL_FALSE,
				stride, reinterpret_cast<const GLvoid *>(2 * sizeof(GLfloat)));
		}

		glDrawArrays(GL_TRIANGLES, 0, vertices.size() / 4);
	}

	if(OpenGL::HasVaoSupport())
		glBindVertexArray(0);
	else
	{
		glDisableVertexAttribArray(vertI);
		glDisableVertexAttribArray(texCoordI);
		glBindBuffer(GL_ARRAY_BUFFER, 0);
	}
	glUseProgram(0);
}



int Font::Width(const string &str, char after) const
{
	return WidthRawString(str, after);
}



int Font::Width(const char *str, size_t length, char after) const
{
	return WidthRawString(string_view(str, length), after);
}



int Font::FormattedWidth(const DisplayText &text, char after) const
{
	int width = -1;
	const string truncText = TruncateText(text, width);
	return width < 0 ? WidthRawString(truncText.c_str(), after) : width;
}



int Font::Height() const noexcept
{
	return height;
}



int Font::Space() const noexcept
{
	return space;
}



void Font::ShowUnderlines(bool show) noexcept
{
	showUnderlines = show || Preferences::Has("Always underline shortcuts");
}



int Font::WidthRawString(string_view sv, char after) const noexcept
{
	float width = 0.f;
	size_t pos = 0;
	char32_t prevChar = 0;

	while(pos < sv.length())
	{
		char32_t c = Utf8::DecodeCodePoint(sv, pos);
		if(c == '_')
			continue;

		if(c == '\r' || c == '\n')
		{
			prevChar = 0;
			continue;
		}

		const GlyphCache &glyph = GetGlyph(c);
		if(glyph.isWhitespace)
		{
			width += space;
			prevChar = 0;
		}
		else
		{
			if(NeedsOpticalGap(prevChar, c))
				width += OPTICAL_GAP;
			width += glyph.advance;
			prevChar = c;
		}
	}

	// Add advance for the 'after' character if provided.
	if(after && after != ' ')
	{
		char32_t afterC = static_cast<unsigned char>(after);
		const GlyphCache &afterGlyph = GetGlyph(afterC);
		if(!afterGlyph.isWhitespace)
			width += afterGlyph.advance;
	}

	return static_cast<int>(ceil(width));
}



string Font::TruncateText(const DisplayText &text, int &width) const
{
	width = -1;
	const auto &layout = text.GetLayout();
	const string &str = text.GetText();
	if(layout.width < 0 || (layout.align == Alignment::LEFT && layout.truncate == Truncate::NONE))
		return str;
	width = layout.width;
	switch(layout.truncate)
	{
		case Truncate::NONE:
			width = WidthRawString(str.c_str());
			return str;
		case Truncate::FRONT:
			return TruncateFront(str, width);
		case Truncate::MIDDLE:
			return TruncateMiddle(str, width);
		case Truncate::BACK:
		default:
			return TruncateBack(str, width);
	}
}



string Font::TruncateBack(const string &str, int &width) const
{
	return TruncateEndsOrMiddle(str, width,
		[](const string &str, const vector<size_t> &offsets, int charCount)
		{
			return str.substr(0, offsets[charCount]) + "...";
		});
}



string Font::TruncateFront(const string &str, int &width) const
{
	return TruncateEndsOrMiddle(str, width,
		[](const string &str, const vector<size_t> &offsets, int charCount)
		{
			return "..." + str.substr(offsets[offsets.size() - 1 - charCount]);
		});
}



string Font::TruncateMiddle(const string &str, int &width) const
{
	return TruncateEndsOrMiddle(str, width,
		[](const string &str, const vector<size_t> &offsets, int charCount)
		{
			int frontCount = (charCount + 1) / 2;
			int backCount = charCount / 2;
			size_t frontEnd = offsets[frontCount];
			size_t backStart = offsets[offsets.size() - 1 - backCount];
			return str.substr(0, frontEnd) + "..." + str.substr(backStart);
		});
}



string Font::TruncateEndsOrMiddle(const string &str, int &width,
	function<string(const string &, const vector<size_t> &, int)> getResultString) const
{
	int firstWidth = WidthRawString(str.c_str());
	if(firstWidth <= width)
	{
		width = firstWidth;
		return str;
	}

	// Pre-compute UTF-8 character boundary offsets.
	vector<size_t> offsets;
	size_t pos = 0;
	while(pos < str.length())
	{
		offsets.push_back(pos);
		Utf8::DecodeCodePoint(str, pos);
	}
	offsets.push_back(str.length());

	int workingChars = 0;
	int workingWidth = 0;

	int low = 0, high = offsets.size() - 2;
	while(low <= high)
	{
		int nextChars = (low + high) / 2;
		int nextWidth = WidthRawString(getResultString(str, offsets, nextChars).c_str());
		if(nextWidth <= width)
		{
			if(nextChars > workingChars)
			{
				workingChars = nextChars;
				workingWidth = nextWidth;
			}
			low = nextChars + (nextChars == low);
		}
		else
			high = nextChars - 1;
	}
	width = workingWidth;
	return getResultString(str, offsets, workingChars);
}
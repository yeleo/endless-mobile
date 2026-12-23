/* Shader.cpp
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

#include "Shader.h"

#include "../Logger.h"

#include <cctype>
#include <cstring>
#include <stdexcept>
#include <string>
#include <vector>

using namespace std;



void Shader::Load(const char *vertex, const char *fragment)
{
	GLuint vertexShader = Compile(vertex, GL_VERTEX_SHADER);
	GLuint fragmentShader = Compile(fragment, GL_FRAGMENT_SHADER);

	program = glCreateProgram();
	if(!program)
		throw runtime_error("Creating OpenGL shader program failed.");

	glAttachShader(program, vertexShader);
	glAttachShader(program, fragmentShader);

	glLinkProgram(program);

	glDetachShader(program, vertexShader);
	glDetachShader(program, fragmentShader);

	GLint status;
	glGetProgramiv(program, GL_LINK_STATUS, &status);
	if(status == GL_FALSE)
	{
		GLint maxLength = 0;
		glGetProgramiv(program, GL_INFO_LOG_LENGTH, &maxLength);
		vector<GLchar> infoLog(maxLength);
		glGetProgramInfoLog(program, maxLength, &maxLength, &infoLog[0]);
		string error(infoLog.data());
		Logger::Log(error, Logger::Level::ERROR);

		throw runtime_error("Linking OpenGL shader program failed.");
	}
}



GLuint Shader::Object() const noexcept
{
	return program;
}



GLint Shader::Attrib(const char *name) const
{
	GLint attrib = glGetAttribLocation(program, name);
	if(attrib == -1)
		throw runtime_error("Attribute \"" + string(name) + "\" not found.");

	return attrib;
}



GLint Shader::Uniform(const char *name) const
{
	GLint uniform = glGetUniformLocation(program, name);
	if(uniform == -1)
		throw runtime_error("Uniform \"" + string(name) + "\" not found.");

	return uniform;
}



GLuint Shader::Compile(const char *str, GLenum type)
{
	GLuint object = glCreateShader(type);
	if(!object)
		throw runtime_error("Shader creation failed.");

	string contents(str);
	if(contents.find("\n//autoversion off\n") == string::npos
		&& !contents.starts_with("//autoversion off\n")
		&& !contents.ends_with("\n//autoversion off"))
	{
		static string version;
		if(version.empty())
		{
			const char *rawGlsl = reinterpret_cast<const char *>(glGetString(GL_SHADING_LANGUAGE_VERSION));
#if defined(__EMSCRIPTEN__) && defined(ES_GLES)
			// WebGL 2.0 (MIN/MAX_WEBGL_VERSION=2) strictly requires GLSL ES 3.00.
			// Some Android minigame runtimes return raw "OpenGL ES GLSL ES 3.20" / "3.10" / "3.0" / "1.00"
			// strings that bypass Emscripten's /^WebGL GLSL ES .../ rewrite and trigger
			// "ERROR: Unsupported or invalid OpenGL ES version" when emitted verbatim as #version <digits> es.
			Logger::Log(string("[ES-Shader] GL_SHADING_LANGUAGE_VERSION=")
				+ (rawGlsl ? rawGlsl : "(null)") + " -> #version 300 es",
				Logger::Level::INFO);
			version = "#version 300 es\n";
#else
			version = "#version ";
			string glsl = rawGlsl ? rawGlsl : "";
			bool found = false;
			for(char c : glsl)
			{
				const unsigned char uc = static_cast<unsigned char>(c);
				if(!found && !isdigit(uc))
					continue;
				if(isspace(uc) || (found && !isdigit(uc) && c != '.'))
					break;
				if(isdigit(uc))
				{
					found = true;
					version += c;
				}
			}
#ifdef ES_GLES
			if(version == "#version ")
				version = "#version 300";
			version += " es\n";
#else
			version += '\n';
#endif
#endif
		}
		contents = version + contents;
	}

	const GLchar *cText = contents.c_str();
	glShaderSource(object, 1, &cText, nullptr);
	glCompileShader(object);

	GLint status;
	glGetShaderiv(object, GL_COMPILE_STATUS, &status);
	if(status == GL_FALSE)
	{
		static const int SIZE = 4096;
		GLchar message[SIZE];
		GLsizei length;

		glGetShaderInfoLog(object, SIZE, &length, message);
		Logger::Log(contents + "\n" + string(message, length), Logger::Level::ERROR);
		throw runtime_error("Shader compilation failed.");
	}

	return object;
}

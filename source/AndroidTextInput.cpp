/* AndroidTextInput.cpp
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

#ifdef __ANDROID__

#include "AndroidTextInput.h"

#include "SDL.h"

#include <jni.h>
#include <mutex>
#include <queue>

namespace {
	std::mutex textQueueMutex;
	std::queue<std::string> textQueue;
}



namespace AndroidTextInput {
	uint32_t EventID()
	{
		static uint32_t eventId = SDL_RegisterEvents(1);
		return eventId;
	}



	void Open(const std::string &title, const std::string &initialText, int maxBytes)
	{
		// Ensure the custom event ID is registered on the main thread before any JNI callback fires.
		EventID();

		JNIEnv *env = static_cast<JNIEnv *>(SDL_AndroidGetJNIEnv());
		if(!env)
			return;
		jobject activity = static_cast<jobject>(SDL_AndroidGetActivity());
		if(!activity)
			return;

		jclass cls = env->GetObjectClass(activity);
		if(!cls)
		{
			env->DeleteLocalRef(activity);
			return;
		}
		jmethodID mid = env->GetMethodID(cls, "openNativeTextInput",
			"(Ljava/lang/String;Ljava/lang/String;I)V");
		env->DeleteLocalRef(cls);
		if(!mid)
		{
			env->DeleteLocalRef(activity);
			return;
		}

		jstring jTitle = env->NewStringUTF(title.c_str());
		jstring jInitial = env->NewStringUTF(initialText.c_str());
		env->CallVoidMethod(activity, mid, jTitle, jInitial, static_cast<jint>(maxBytes));

		if(jTitle)
			env->DeleteLocalRef(jTitle);
		if(jInitial)
			env->DeleteLocalRef(jInitial);
		env->DeleteLocalRef(activity);
	}



	bool PopText(std::string &out)
	{
		std::lock_guard<std::mutex> lock(textQueueMutex);
		if(textQueue.empty())
			return false;
		out = std::move(textQueue.front());
		textQueue.pop();
		return true;
	}
}



extern "C" JNIEXPORT void JNICALL
Java_com_github_thewierdnut_endless_1mobile_ESActivity_nativeSubmitTextInput(
	JNIEnv *env, jobject /*thiz*/, jstring text)
{
	if(!env || !text)
		return;

	const char *chars = env->GetStringUTFChars(text, nullptr);
	if(!chars)
		return;

	std::string utf8(chars);
	env->ReleaseStringUTFChars(text, chars);

	{
		std::lock_guard<std::mutex> lock(textQueueMutex);
		textQueue.push(std::move(utf8));
	}

	SDL_Event event{};
	event.type = AndroidTextInput::EventID();
	SDL_PushEvent(&event);
}

#endif

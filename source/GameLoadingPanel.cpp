/* GameLoadingPanel.cpp
Copyright (c) 2021 by Michael Zahniser

Endless Sky is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version.

Endless Sky is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details.

You should have received a copy of the GNU General Public License along with
this program. If not, see <https://www.gnu.org/licenses/>.
*/

#include "GameLoadingPanel.h"

#include "audio/Audio.h"
#include "Conversation.h"
#include "ConversationPanel.h"
#include "CrashState.h"
#include "DialogPanel.h"
#include "text/Font.h"
#include "text/FontSet.h"
#include "GameData.h"
#include "image/MaskManager.h"
#include "MenuAnimationPanel.h"
#include "MenuPanel.h"
#include "PilotProfile.h"
#include "PlayerInfo.h"
#include "Point.h"
#include "image/SpriteLoadManager.h"
#include "image/SpriteSet.h"
#include "shader/StarField.h"
#include "TaskQueue.h"
#include "UI.h"

#include "opengl.h"
#ifdef __EMSCRIPTEN__
#include "SDL.h"
#include <emscripten.h>
extern "C" void esLogBootPerfWindow(uint32_t fontPrewarmMs);
#endif

namespace {
#ifdef __EMSCRIPTEN__
	// ~450 highest-frequency Chinese characters used across menus, HUD, map, missions,
	// shipyard, trade, and starter dialogs so first-open UI panels never stall FreeType.
	const char *const PREWARM_CJK_CHARS =
		"的一是在不了有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总次品式活设及管特件长求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严首底液官德随病苏失尔死讲配女黄推显谈罪神艺呢席含企望密批营项防举球英氧势告李台落纪冷拥误云星舰穹港飞航船舱货客委任托盟邦共图星系跃迁盾体能燃量热过载武器装备造整贸易银行招雇佣离停靠锁定目标雷达航向指引档案志设置音画触控按钮返取消确认继存档新开始读退出胜利失败警告提示危险";
#endif
}



GameLoadingPanel::GameLoadingPanel(PlayerInfo &player, TaskQueue &queue, const Conversation &conversation,
	UI &gamePanels, bool &finishedLoading)
	: player(player), queue(queue), conversation(conversation), gamePanels(gamePanels),
		finishedLoading(finishedLoading), loadingCircle(140.f, 60)
{
	SetIsFullScreen(true);
}



void GameLoadingPanel::Step()
{
#ifdef __EMSCRIPTEN__
	progress = 0.85 * GameData::GetProgress();
#else
	progress = GameData::GetProgress();
#endif

	queue.ProcessSyncTasks();
	if(GameData::IsLoaded())
	{
#ifdef __EMSCRIPTEN__
		if(!prewarmStarted)
		{
			prewarmStarted = true;
			const uint32_t tPre0 = SDL_GetTicks();
			FontSet::Get(14).PrewarmGlyphs(PREWARM_CJK_CHARS);
			FontSet::Get(16).PrewarmGlyphs(PREWARM_CJK_CHARS);
			FontSet::Get(18).PrewarmGlyphs(PREWARM_CJK_CHARS);
			fontPrewarmMs = SDL_GetTicks() - tPre0;

			// Finish loading game data before querying starter sprites for GPU prewarm.
			SpriteSet::CheckReferences();
			Audio::CheckReferences();
			GameData::FinishLoading();

			PilotProfile::LoadProfiles();
			player.LoadRecent();
			GameData::GetMaskManager().ScaleMasks();

			SpriteLoadManager::BeginStarterPrewarm();
			progress = 0.85;
			EM_ASM({
				var g = (typeof globalThis !== 'undefined') ? globalThis
					: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
				if (g && typeof g.__esBootProgress === 'function')
					g.__esBootProgress(0.85, '正在预热尾焰与起始舰船...');
			});
			return;
		}
		if(!prewarmFinished)
		{
			const bool done = SpriteLoadManager::StepStarterPrewarm(6);
			uint32_t spLoaded = 0, spTotal = 0, spMs = 0;
			SpriteLoadManager::GetStarterPrewarmStats(spLoaded, spTotal, spMs);
			const double preFrac = spTotal > 0 ? static_cast<double>(spLoaded) / spTotal : 1.0;
			progress = 0.85 + 0.15 * preFrac;
			EM_ASM({
				var g = (typeof globalThis !== 'undefined') ? globalThis
					: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
				if (g && typeof g.__esBootProgress === 'function')
					g.__esBootProgress($0, '正在预热尾焰与起始舰船 (' + $1 + '/' + $2 + ')');
			}, progress, spLoaded, spTotal);
			if(!done)
				return;

			prewarmFinished = true;
			progress = 1.0;
			EM_ASM({
				var g = (typeof globalThis !== 'undefined') ? globalThis
					: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
				if (g && typeof g.__esBootProgress === 'function')
					g.__esBootProgress(1.0, '就绪');
				if (g && typeof g.__esBootComplete === 'function') g.__esBootComplete();
				if (g && g.__esBootPerf) {
					g.__esBootPerf.fontPrewarmMs = $0;
					g.__esBootPerf.starterPrewarmMs = $1;
					g.__esBootPerf.starterPrewarmLoaded = $2;
					g.__esBootPerf.starterPrewarmTotal = $3;
				}
				console.log('[ES-BootPerf] stage3 fontPrewarm=' + $0 + 'ms starterPrewarm=' + $1 + 'ms(' + $2 + '/' + $3 + ')');
				if (g && typeof setTimeout === 'function' && !g.__esBootPerfTimerSet) {
					g.__esBootPerfTimerSet = true;
					setTimeout(function () {
						var mod = g.Module || (typeof Module !== 'undefined' ? Module : null);
						if (mod && typeof mod.ccall === 'function') {
							try {
								mod.ccall('esLogBootPerfWindow', null, ['number'], [$0]);
							} catch (_) {}
						}
					}, 15000);
				}
			}, fontPrewarmMs, spMs, spLoaded, spTotal);
		}
#else
		// Now that we have finished loading all the basic sprites and sounds, we can look for invalid file paths,
		// e.g. due to capitalization errors or other typos.
		SpriteSet::CheckReferences();
		Audio::CheckReferences();
		// Set the game's initial internal state.
		GameData::FinishLoading();

		PilotProfile::LoadProfiles();
		player.LoadRecent();

		// All sprites with collision masks should also have their 1x scaled versions, so create
		// any additional scaled masks from the default one.
		GameData::GetMaskManager().ScaleMasks();
#endif

		GetUI().Pop(this);
		if(conversation.IsEmpty())
		{
			GetUI().Push(new MenuPanel(player, gamePanels));
			GetUI().Push(new MenuAnimationPanel());
		}
		else
		{
			GetUI().Push(new MenuAnimationPanel());

			auto *talk = new ConversationPanel(player, conversation);

			UI &ui = GetUI();
			talk->SetCallback([&ui](int response) { ui.Quit(); });
			GetUI().Push(talk);
		}
		if (CrashState::HasCrashed())
		{
			GetUI().Push(DialogPanel::Info("Endless Sky crashed during a previously attempted load. "
											 "\"Reduced Graphics\" mode has been turned on, and all "
											 "plugins have been disabled. Please remove or disable any plugins "
											 "you do not need before restarting."));
		}

		finishedLoading = true;
		CrashState::Set(CrashState::LOADED);
	}
}



void GameLoadingPanel::Draw()
{
	glClear(GL_COLOR_BUFFER_BIT);
	GameData::Background().Draw(Point());

	GameData::DrawMenuBackground(this);

	// Draw the loading circle.
	loadingCircle.Draw(Point(), progress);
}

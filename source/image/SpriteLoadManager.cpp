/* SpriteLoadManager.cpp
Copyright (c) 2026 by Amazinite

Endless Sky is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version.

Endless Sky is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details.

You should have received a copy of the GNU General Public License along with
this program. If not, see <https://www.gnu.org/licenses/>.
*/

#include "SpriteLoadManager.h"

#include "../Drawable.h"
#include "ImageSet.h"
#include "../Preferences.h"
#include "Sprite.h"
#include "SpriteSet.h"
#include "../TaskQueue.h"

#ifdef __EMSCRIPTEN__
#include "../Fleet.h"
#include "../Minable.h"
#include "../Planet.h"
#include "../Ship.h"
#include "../StellarObject.h"
#include "../System.h"
#include "../text/Font.h"
#include "SDL.h"
#include <emscripten.h>
#include <unordered_map>
#include <unordered_set>
#endif

#include <algorithm>
#include <atomic>
#include <deque>
#include <map>
#include <queue>
#include <set>

using namespace std;

namespace {
	// If true, sprites will be loaded but not uploaded. Used when the game doesn't
	// need to create a game window (e.g. during testing or when in console-only mode)
	bool preventSpriteUpload = false;

	// Tracks the progress of loading the sprites when the game starts.
	std::atomic<bool> queuedAllImages = false;
	std::atomic<int> spritesLoaded = 0;
	std::atomic<int> totalSprites = 0;
	// List of image sets that are waiting to be loaded at game start.
	mutex imageQueueMutex;
	queue<shared_ptr<ImageSet>> imageQueue;

	// The root folders (starting from the images folder) that use deferred loading.
	set<string> deferredFolders;
	// The sprites that use deferred loading.
	map<const Sprite *, shared_ptr<ImageSet>> deferred;
	// Cap GPU-resident landscapes, thumbnails, stellar objects, ships, backgrounds, and other remote sprites.
	const size_t LANDSCAPE_LRU_LIMIT = 20;
	const size_t THUMBNAIL_LRU_LIMIT = 80;
	const size_t STELLAR_LRU_LIMIT = 80;
	const size_t SHIP_LRU_LIMIT = 96;
	const size_t OTHER_REMOTE_LRU_LIMIT = 64;
	const size_t BACKGROUND_LRU_LIMIT = 4;
	map<const Sprite *, int> preloadedLandscapes;
	// Stellar objects and thumbnails remain loaded for up to 100 in-game days before they're culled. This prevents
	// us from repeatedly reloading sprites that the player is frequently encountering.
	const int DAY_LIMIT = 100;
	map<const Sprite *, int> loadedStellarObjects;
	map<const Sprite *, int> loadedThumbnails;
	// Scenes remain loaded for only one in-game day before they're culled, as they are not commonly requested.
	// Most scenes are only ever used in a single conversation, for example.
	set<const Sprite *> loadedScenes;
	// Missions and events can add new sprites to the player's current area that may need to be loaded.
	// The code that makes these changes may not have access to the TaskQueue in UI, so they
	// instead send a message to the SpriteLoadManager to tell the current Panel to recheck which
	// sprites should be loaded.
	bool recheckThumbnails = false;
	bool recheckStellarObjects = false;

#ifdef __EMSCRIPTEN__
	constexpr uint32_t REMOTE_RETRY_COOLDOWN_MS = 8000;
	unordered_set<const Sprite *> remoteFetching;
	unordered_map<const Sprite *, uint32_t> remoteFailedAt;
	unordered_map<const Sprite *, size_t> remotePendingCount;
	unordered_map<const Sprite *, bool> remoteHadFailure;
	unordered_map<string, vector<const Sprite *>> remoteWaiters;
	vector<pair<string, bool>> remoteReadyQueue;
	deque<pair<string, bool>> remotePendingProcess;
	mutex remoteReadyMutex;
	unordered_set<string> requestedRelPaths;

	// Monotonic LRU clock (decoupled from in-game day counters used by CullOldImages).
	constexpr uint32_t ACTIVE_PROTECT_FRAMES = 60;
	uint64_t lruClock = 0;
	uint32_t bootPerfDecodeMaskMs = 0;
	uint32_t bootPerfUploadMs = 0;
	uint32_t bootPerfSpriteCount = 0;
	uint32_t bootPerfFirstLogMs = 0;
	bool bootPerfSummaryEmitted = false;

	// Stage 3 first-flight prewarm state (flares, starter ships, basic FX & Rutilicus bodies).
	const char *const STARTER_PREWARM_SPRITES[] = {
		"ship/shuttle",
		"ship/heavy shuttle",
		"ship/star barge",
		"ship/sparrow",
		"ship/flivver",
		"ship/bounder",
		"effect/ion flare/tiny",
		"effect/ion flare/small",
		"effect/ion flare/medium",
		"effect/plasma flare/tiny",
		"effect/plasma flare/small",
		"effect/plasma flare/medium",
		"effect/atomic flare/tiny",
		"effect/atomic flare/small",
		"effect/atomic flare/medium",
		"effect/jump drive",
		"effect/spark",
		"effect/explosion/tiny",
		"effect/explosion/small",
		"effect/blaster impact",
		"effect/laser impact",
		"projectile/blaster",
		"projectile/heavy blaster",
		"projectile/laser",
		"projectile/particle beam",
		"star/g5",
		"planet/cloud6",
		"planet/rock6",
		"planet/rock13-b",
		"planet/gas14",
		"planet/ice7-b",
	};
	constexpr uint32_t STARTER_PREWARM_TIMEOUT_MS = 1500;
	vector<const Sprite *> starterPrewarmList;
	uint32_t starterPrewarmStartMs = 0;
	uint32_t starterPrewarmElapsedMs = 0;
	uint32_t starterPrewarmLoaded = 0;
	uint32_t starterPrewarmTotal = 0;
	bool starterPrewarmDone = false;

	unordered_map<const Sprite *, uint64_t> lruLandscapes;
	unordered_map<const Sprite *, uint64_t> lruThumbnails;
	unordered_map<const Sprite *, uint64_t> lruStellarObjects;
	unordered_map<const Sprite *, uint64_t> lruShips;
	unordered_map<const Sprite *, uint64_t> lruOtherRemote;
	unordered_map<const Sprite *, uint64_t> lruBackgrounds;

	void TouchLruAndCap(unordered_map<const Sprite *, uint64_t> &lru, const Sprite *sprite, size_t limit)
	{
		if(!sprite)
			return;
		lru[sprite] = ++lruClock;
		sprite->TouchUsedFrame(SpriteLoadManager::activeFrameStamp);
		while(lru.size() > limit)
		{
			auto oldest = lru.end();
			for(auto it = lru.begin(); it != lru.end(); ++it)
			{
				if(it->first == sprite)
					continue;
				// True LRU protection: never evict sprites actively rendered within the last 60 frames.
				const uint32_t lastFrame = it->first ? it->first->LastUsedFrame() : 0;
				if(lastFrame != 0 && (SpriteLoadManager::activeFrameStamp - lastFrame) <= ACTIVE_PROTECT_FRAMES)
					continue;
				if(oldest == lru.end() || it->second < oldest->second)
					oldest = it;
			}
			if(oldest == lru.end())
				break;
			const Sprite *victim = oldest->first;
			lru.erase(oldest);
			if(victim)
			{
				loadedStellarObjects.erase(victim);
				loadedThumbnails.erase(victim);
				SpriteSet::Modify(victim->Name())->Unload();
			}
		}
	}

	unordered_map<const Sprite *, uint64_t> *SelectRemoteLru(const Sprite *sprite, size_t &limitOut)
	{
		if(!sprite)
			return nullptr;
		const string &name = sprite->Name();
		if(name.starts_with("land/"))
		{
			limitOut = LANDSCAPE_LRU_LIMIT;
			return &lruLandscapes;
		}
		if(name.starts_with("thumbnail/") || name.starts_with("outfit/"))
		{
			limitOut = THUMBNAIL_LRU_LIMIT;
			return &lruThumbnails;
		}
		if(name.starts_with("star/") || name.starts_with("planet/"))
		{
			limitOut = STELLAR_LRU_LIMIT;
			return &lruStellarObjects;
		}
		if(name.starts_with("ship/"))
		{
			limitOut = SHIP_LRU_LIMIT;
			return &lruShips;
		}
		if(name.starts_with("effect/") || name.starts_with("asteroid/") || name.starts_with("projectile/"))
		{
			limitOut = OTHER_REMOTE_LRU_LIMIT;
			return &lruOtherRemote;
		}
		if(name.starts_with("_menu/haze") || name.starts_with("ui/milky way"))
		{
			limitOut = BACKGROUND_LRU_LIMIT;
			return &lruBackgrounds;
		}
		return nullptr;
	}

	void RefreshRemoteLru(const Sprite *sprite)
	{
		if(!sprite || preventSpriteUpload)
			return;
		size_t limit = 0;
		if(auto *lru = SelectRemoteLru(sprite, limit))
		{
			auto it = lru->find(sprite);
			if(it != lru->end())
				it->second = ++lruClock;
		}
	}

	void RegisterRemoteLoaded(const Sprite *sprite)
	{
		if(!sprite || preventSpriteUpload)
			return;
		size_t limit = 0;
		if(auto *lru = SelectRemoteLru(sprite, limit))
			TouchLruAndCap(*lru, sprite, limit);
		const string &name = sprite->Name();
		if(name.starts_with("thumbnail/") || name.starts_with("outfit/"))
			loadedThumbnails[sprite] = 0;
		else if(name.starts_with("star/") || name.starts_with("planet/"))
			loadedStellarObjects[sprite] = 0;
		else if(name.starts_with("scene/"))
			loadedScenes.insert(sprite);
	}
#endif

	// Determine whether the given path or name is for a sprite whose loading
	// should be deferred until needed.
	bool IsDeferredFolder(const filesystem::path &path)
	{
		if(path.empty())
			return false;
		filesystem::path pathStart = *path.begin();
		return deferredFolders.contains(pathStart.string());
	}

	// Loads a sprite and queues it for upload to the GPU.
	void UnloadSprite(TaskQueue &queue, const Sprite *sprite)
	{
		// Don't unload sprites if they were never uploaded to begin with.
		if(preventSpriteUpload)
			return;
		// Unloading needs to be queued on the main thread.
		queue.Run({}, [name = sprite->Name()] { SpriteSet::Modify(name)->Unload(); });
	}

	// Functions for queueing the loading of sprites at game start.
	void LoadSpriteQueued(TaskQueue &queue, const shared_ptr<ImageSet> &image);
	// Loads a sprite from the image queue, recursively.
	void LoadSpriteQueued(TaskQueue &queue)
	{
		if(imageQueue.empty())
			return;

		// Start loading the next image in the list.
		// This is done to save memory on startup.
		LoadSpriteQueued(queue, imageQueue.front());
		imageQueue.pop();
	}

	// Loads a sprite from the given image, with progress tracking.
	// Recursively loads the next image in the queue, if any.
	void LoadSpriteQueued(TaskQueue &queue, const shared_ptr<ImageSet> &image)
	{
		// Deferred images are only minimally loaded so that their dimensions are known.
		Sprite *sprite = SpriteSet::Modify(image->Name());
		if(deferred.contains(sprite))
		{
			queue.Run([image, sprite] { image->LoadDimensions(sprite); },
				[&queue]
				{
					++spritesLoaded;
					// Start loading the next image in the queue, if any.
					lock_guard lock(imageQueueMutex);
					LoadSpriteQueued(queue);
				});
		}
		else
		{
			queue.Run([image] { image->Load(); },
				[image, sprite, &queue]
				{
					image->Upload(sprite, !preventSpriteUpload);
					++spritesLoaded;

					// Start loading the next image in the queue, if any.
					lock_guard lock(imageQueueMutex);
					LoadSpriteQueued(queue);
				});
		}
	}
}



void SpriteLoadManager::Init(TaskQueue &queue, map<string, shared_ptr<ImageSet>> images)
{
	// From the name, strip out any frame number, plus the extension.
	for(auto &[name, imageSet] : images)
	{
		// This should never happen, but just in case:
		if(!imageSet)
			continue;

		// Reduce the set of images to those that are valid.
		imageSet->ValidateFrames();
		// Keep track of which images should use deferred loading.
#ifdef __EMSCRIPTEN__
		if(IsDeferredFolder(name) || imageSet->IsRemote())
#else
		if(IsDeferredFolder(name))
#endif
			deferred[SpriteSet::Get(name)] = imageSet;
		lock_guard lock(imageQueueMutex);
		imageQueue.push(std::move(imageSet));
		++totalSprites;
	}
	queuedAllImages = true;

	// Launch the tasks to actually load the images, making sure not to exceed the amount
	// of tasks the main thread can handle in a single frame to limit peak memory usage.
	{
		lock_guard lock(imageQueueMutex);
		for(int i = 0; i < TaskQueue::MAX_SYNC_TASKS; ++i)
			LoadSpriteQueued(queue);
	}
}



void SpriteLoadManager::PreventSpriteUpload()
{
	preventSpriteUpload = true;
}



void SpriteLoadManager::FindDeferredFolders()
{
#ifdef __EMSCRIPTEN__
	// Web/Minigame streams all non-core image folders on demand from CDN.
	deferredFolders = {
		"land", "scene", "planet", "star", "ship", "outfit", "thumbnail",
		"projectile", "effect", "label", "asteroid", "icon"
	};
#else
	// Landscape images are always deferred.
	if(Preferences::Has("Defer loading images"))
		deferredFolders = {"land", "thumbnail", "outfit", "scene", "star", "planet"};
	else
		deferredFolders = {"land"};
#endif
}



double SpriteLoadManager::Progress()
{
	double spriteProgress = 0.;
	if(queuedAllImages)
	{
		if(!totalSprites)
			spriteProgress = 1.;
		else
			spriteProgress = static_cast<double>(spritesLoaded) / totalSprites;
	}
	return spriteProgress;
}



void SpriteLoadManager::LoadSprite(TaskQueue &queue, const shared_ptr<ImageSet> &image)
{
	queue.Run([image] { image->Load(); },
		[image] { image->Upload(SpriteSet::Modify(image->Name()), !preventSpriteUpload); });
}



bool SpriteLoadManager::IsDeferred(const Sprite *sprite)
{
	return deferred.contains(sprite);
}



void SpriteLoadManager::LoadDeferred(TaskQueue &queue, const Drawable &drawable)
{
	LoadDeferred(queue, drawable.GetSprite());
}



void SpriteLoadManager::LoadDeferred(TaskQueue &queue, const Sprite *sprite)
{
	// Make sure this sprite actually is one that uses deferred loading.
	auto dit = deferred.find(sprite);
	if(!sprite || dit == deferred.end())
		return;

	const string &name = sprite->Name();
	const shared_ptr<ImageSet> &image = dit->second;
#ifdef __EMSCRIPTEN__
	if(image->IsRemote())
	{
		RequestRemoteSprite(sprite, 0);
		return;
	}
#endif
	if(name.starts_with("land/"))
		LoadLandscape(queue, sprite, image);
	else if(name.starts_with("thumbnail/") || name.starts_with("outfit/"))
		LoadThumbnail(queue, sprite, image);
	else if(name.starts_with("star/") || name.starts_with("planet/"))
		LoadStellarObject(queue, sprite, image);
	else if(name.starts_with("scene/"))
		LoadScene(queue, sprite, image);
}



void SpriteLoadManager::CullOldImages(TaskQueue &queue)
{
	auto Cull = [&queue](map<const Sprite *, int> &loadedSprites) -> void {
		for(auto it = loadedSprites.begin(); it != loadedSprites.end(); )
		{
			++it->second;
			if(it->second >= DAY_LIMIT)
			{
#ifdef __EMSCRIPTEN__
				const Sprite *victim = it->first;
				if(victim)
				{
					const uint32_t lastFrame = victim->LastUsedFrame();
					if(lastFrame != 0 && (activeFrameStamp - lastFrame) <= ACTIVE_PROTECT_FRAMES)
					{
						++it;
						continue;
					}
					lruStellarObjects.erase(victim);
					lruThumbnails.erase(victim);
					if(!preventSpriteUpload)
						SpriteSet::Modify(victim->Name())->Unload();
				}
#else
				UnloadSprite(queue, it->first);
#endif
				it = loadedSprites.erase(it);
			}
			else
				++it;
		}
	};

	Cull(loadedStellarObjects);
	Cull(loadedThumbnails);

	for(const Sprite *sprite : loadedScenes)
	{
#ifdef __EMSCRIPTEN__
		if(sprite && !preventSpriteUpload)
			SpriteSet::Modify(sprite->Name())->Unload();
#else
		UnloadSprite(queue, sprite);
#endif
	}
	loadedScenes.clear();
}



void SpriteLoadManager::SetRecheckThumbnails()
{
	recheckThumbnails = true;
}



bool SpriteLoadManager::RecheckThumbnails()
{

	bool ret = recheckThumbnails;
	recheckThumbnails = false;
	return ret;
}



void SpriteLoadManager::SetRecheckStellarObjects()
{
	recheckStellarObjects = true;
}



bool SpriteLoadManager::RecheckStellarObjects()
{
	bool ret = recheckStellarObjects;
	recheckStellarObjects = false;
	return ret;
}



void SpriteLoadManager::LoadLandscape(TaskQueue &queue, const Sprite *sprite, const shared_ptr<ImageSet> &image)
{
	// If this sprite is one of the currently loaded ones, there is no need to
	// load it again. But, make note of the fact that it is the most recently
	// asked-for sprite.
	map<const Sprite *, int>::iterator pit = preloadedLandscapes.find(sprite);
	if(pit != preloadedLandscapes.end())
	{
		for(pair<const Sprite *const, int> &it : preloadedLandscapes)
			if(it.second < pit->second)
				++it.second;

		pit->second = 0;
		return;
	}

	// This sprite is not currently preloaded. Check to see whether we already
	// have the maximum number of sprites loaded, in which case the oldest one
	// must be unloaded to make room for this one.
	pit = preloadedLandscapes.begin();
	while(pit != preloadedLandscapes.end())
	{
		++pit->second;
		if(pit->second >= static_cast<int>(LANDSCAPE_LRU_LIMIT))
		{
			UnloadSprite(queue, pit->first);
			pit = preloadedLandscapes.erase(pit);
		}
		else
			++pit;
	}

	// Now, load all the files for this sprite.
	preloadedLandscapes[sprite] = 0;
	LoadSprite(queue, image);
}



void SpriteLoadManager::LoadStellarObject(TaskQueue &queue, const Sprite *sprite, const shared_ptr<ImageSet> &image)
{
	map<const Sprite *, int>::iterator it = loadedStellarObjects.find(sprite);
	if(it != loadedStellarObjects.end())
	{
		for(auto &entry : loadedStellarObjects)
			if(entry.second < it->second)
				++entry.second;
		it->second = 0;
		return;
	}
	for(it = loadedStellarObjects.begin(); it != loadedStellarObjects.end(); )
	{
		++it->second;
		if(it->second >= static_cast<int>(STELLAR_LRU_LIMIT))
		{
			UnloadSprite(queue, it->first);
			it = loadedStellarObjects.erase(it);
		}
		else
			++it;
	}
	loadedStellarObjects[sprite] = 0;
	LoadSprite(queue, image);
}



void SpriteLoadManager::LoadThumbnail(TaskQueue &queue, const Sprite *sprite, const shared_ptr<ImageSet> &image)
{
	map<const Sprite *, int>::iterator it = loadedThumbnails.find(sprite);
	if(it != loadedThumbnails.end())
	{
		for(auto &entry : loadedThumbnails)
			if(entry.second < it->second)
				++entry.second;
		it->second = 0;
		return;
	}
	for(it = loadedThumbnails.begin(); it != loadedThumbnails.end(); )
	{
		++it->second;
		if(it->second >= static_cast<int>(THUMBNAIL_LRU_LIMIT))
		{
			UnloadSprite(queue, it->first);
			it = loadedThumbnails.erase(it);
		}
		else
			++it;
	}
	loadedThumbnails[sprite] = 0;
	LoadSprite(queue, image);
}



void SpriteLoadManager::LoadScene(TaskQueue &queue, const Sprite *sprite, const shared_ptr<ImageSet> &image)
{
	if(!loadedScenes.insert(sprite).second)
		return;

	LoadSprite(queue, image);
}



#ifdef __EMSCRIPTEN__
uint32_t SpriteLoadManager::activeFrameStamp = 1;

void SpriteLoadManager::AdvanceFrame() noexcept
{
	if(++activeFrameStamp == 0)
		activeFrameStamp = 1;
}

extern "C" EMSCRIPTEN_KEEPALIVE void esOnCdnAssetReady(const char *relPath, int ok)
{
	if(!relPath)
		return;
	lock_guard lock(remoteReadyMutex);
	remoteReadyQueue.emplace_back(relPath, ok != 0);
}



void SpriteLoadManager::RequestRemoteSprite(const Sprite *sprite, int priority)
{
	if(!sprite)
		return;
	if(sprite->IsLoaded())
	{
		RefreshRemoteLru(sprite);
		return;
	}
	auto dit = deferred.find(sprite);
	if(dit == deferred.end())
		return;
	const shared_ptr<ImageSet> &image = dit->second;
	if(!image)
		return;

	// Already in flight or still inside failure retry cooldown.
	if(remoteFetching.contains(sprite))
		return;
	if(auto fit = remoteFailedAt.find(sprite); fit != remoteFailedAt.end())
	{
		if(SDL_GetTicks() - fit->second < REMOTE_RETRY_COOLDOWN_MS)
			return;
		remoteFailedAt.erase(fit);
	}

	// If local files are already present (either core UI or previously fetched), queue
	// through remotePendingProcess so decoding/upload obeys the 5ms per-frame budget.
	if(!image->IsRemote() || image->AllFramesLocal())
	{
		remoteFetching.insert(sprite);
		remotePendingCount[sprite] = 1;
		remoteHadFailure[sprite] = false;
		const string key = "__local__" + sprite->Name();
		remoteWaiters[key].push_back(sprite);
		remotePendingProcess.emplace_back(key, true);
		return;
	}

	auto missing = image->MissingRemoteFrames();
	if(missing.empty())
	{
		remoteFetching.insert(sprite);
		remotePendingCount[sprite] = 1;
		remoteHadFailure[sprite] = false;
		const string key = "__local__" + sprite->Name();
		remoteWaiters[key].push_back(sprite);
		remotePendingProcess.emplace_back(key, true);
		return;
	}

	remoteFetching.insert(sprite);
	remotePendingCount[sprite] = missing.size();
	remoteHadFailure[sprite] = false;

	for(const auto &[relPath, cdnUrl] : missing)
	{
		remoteWaiters[relPath].push_back(sprite);
		if(requestedRelPaths.insert(relPath).second)
		{
			EM_ASM({
				var rel = UTF8ToString($0);
				var url = UTF8ToString($1);
				var prio = $2;
				var g = (typeof globalThis !== 'undefined') ? globalThis
					: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
				var mod = (typeof Module !== 'undefined') ? Module : (g ? g.Module : null);
				if (g && typeof g.__esFetchCdnAsset === 'function') {
					g.__esFetchCdnAsset(rel, url, prio);
				} else if (mod && typeof mod.ccall === 'function') {
					mod.ccall('esOnCdnAssetReady', null, ['string', 'number'], [rel, 0]);
				}
			}, relPath.c_str(), cdnUrl.c_str(), priority);
		}
	}
}



namespace {
	// Deferred smooth prefetch queue so takeoff/jump never bursts dozens of CDN requests on frame 0.
	deque<pair<const Sprite *, int>> deferredPrefetchQueue;
	unordered_set<const Sprite *> deferredPrefetchSet;
}

void SpriteLoadManager::EnqueueDeferred(const Sprite *sprite, int priority)
{
	if(!sprite || sprite->IsLoaded())
		return;
	if(deferredPrefetchSet.insert(sprite).second)
		deferredPrefetchQueue.emplace_back(sprite, priority);
}

static void DrainRemoteCallbacks(uint32_t frameBudgetMs, size_t maxItemsPerFrame)
{
	{
		lock_guard lock(remoteReadyMutex);
		if(!remoteReadyQueue.empty())
		{
			for(auto &item : remoteReadyQueue)
				remotePendingProcess.push_back(std::move(item));
			remoteReadyQueue.clear();
		}
	}
	if(remotePendingProcess.empty() && deferredPrefetchQueue.empty())
		return;

	constexpr size_t MAX_PREFETCH_ENQUEUE_PER_FRAME = 2;
	const uint32_t t0 = SDL_GetTicks();
	size_t processed = 0;

	// Smoothly drain a few deferred neighbor/fleet/asteroid prefetch entries each frame.
	size_t enqueued = 0;
	while(!deferredPrefetchQueue.empty() && enqueued < MAX_PREFETCH_ENQUEUE_PER_FRAME)
	{
		auto [sp, prio] = deferredPrefetchQueue.front();
		deferredPrefetchQueue.pop_front();
		deferredPrefetchSet.erase(sp);
		if(sp && !sp->IsLoaded())
		{
			SpriteLoadManager::RequestRemoteSprite(sp, prio);
			++enqueued;
		}
	}

	vector<string> unlinkPaths;
	while(!remotePendingProcess.empty())
	{
		if(processed >= maxItemsPerFrame || (processed > 0 && (SDL_GetTicks() - t0) >= frameBudgetMs))
			break;
		auto [relPath, ok] = std::move(remotePendingProcess.front());
		remotePendingProcess.pop_front();
		++processed;

		const bool isLocalQueued = relPath.starts_with("__local__");
		if(!isLocalQueued)
			requestedRelPaths.erase(relPath);
		auto wit = remoteWaiters.find(relPath);
		if(wit == remoteWaiters.end())
			continue;
		vector<const Sprite *> waiters = std::move(wit->second);
		remoteWaiters.erase(wit);

		bool uploadedAny = false;
		for(const Sprite *sprite : waiters)
		{
			if(!ok)
				remoteHadFailure[sprite] = true;
			auto cit = remotePendingCount.find(sprite);
			if(cit == remotePendingCount.end())
				continue;
			if(cit->second > 0)
				--cit->second;
			if(cit->second == 0)
			{
				bool hadFail = remoteHadFailure[sprite];
				remotePendingCount.erase(cit);
				remoteHadFailure.erase(sprite);
				remoteFetching.erase(sprite);

				auto dit = deferred.find(sprite);
				if(dit == deferred.end() || !dit->second)
					continue;
				if(hadFail || !dit->second->AllFramesLocal())
				{
					remoteFailedAt[sprite] = SDL_GetTicks();
					continue;
				}
				remoteFailedAt.erase(sprite);
				const uint32_t tLoad0 = SDL_GetTicks();
				dit->second->Load();
				const uint32_t tUp0 = SDL_GetTicks();
				dit->second->Upload(SpriteSet::Modify(dit->second->Name()), !preventSpriteUpload);
				const uint32_t tUp1 = SDL_GetTicks();
				if(!bootPerfFirstLogMs)
					bootPerfFirstLogMs = tLoad0;
				bootPerfDecodeMaskMs += (tUp0 - tLoad0);
				bootPerfUploadMs += (tUp1 - tUp0);
				++bootPerfSpriteCount;
				RegisterRemoteLoaded(sprite);
				// Collect ALL remote frame paths of this ImageSet so multi-frame
				// sprites never leak frames 0..N-2 in MEMFS.
				if(dit->second->IsRemote())
				{
					for(const auto &framePath : dit->second->AllRemoteFramePaths())
						unlinkPaths.push_back(framePath);
					uploadedAny = true;
				}
			}
		}
		if(uploadedAny && !isLocalQueued)
			unlinkPaths.push_back(relPath);
	}
	// Deduplicate before unlinking and notifying cdn_loader.
	sort(unlinkPaths.begin(), unlinkPaths.end());
	unlinkPaths.erase(unique(unlinkPaths.begin(), unlinkPaths.end()), unlinkPaths.end());
	for(const auto &rel : unlinkPaths)
	{
		// Release the temporary MEMFS copy now that all waiters finished uploading to the GPU.
		// Browser HTTP cache / minigame USER_DATA_PATH LRU retains the on-disk copy.
		EM_ASM({
			var g = (typeof globalThis !== 'undefined') ? globalThis
				: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
			var fs = (typeof FS !== 'undefined') ? FS : (g && g.Module && g.Module.FS ? g.Module.FS : null);
			var rel = UTF8ToString($0);
			var p = (rel.charAt(0) === '/') ? rel : ('/' + rel);
			if (fs) {
				try { fs.unlink(p); } catch (_) {}
			}
			if (g && g.__esCdnLoader && typeof g.__esCdnLoader.onMemfsUnlinked === 'function') {
				g.__esCdnLoader.onMemfsUnlinked(p);
			}
		}, rel.c_str());
	}
}



void SpriteLoadManager::ProcessRemoteCallbacks()
{
	// Time-slice decoding + Mask::Create + GPU upload to <= 4ms & <= 1 item per frame during gameplay.
	DrainRemoteCallbacks(4, 1);
}



void SpriteLoadManager::BeginStarterPrewarm()
{
	starterPrewarmList.clear();
	starterPrewarmStartMs = SDL_GetTicks();
	starterPrewarmElapsedMs = 0;
	starterPrewarmLoaded = 0;
	starterPrewarmDone = false;

	for(const char *name : STARTER_PREWARM_SPRITES)
	{
		const Sprite *sp = SpriteSet::Get(name);
		if(!sp)
			continue;
		if(!sp->IsLoaded() && !deferred.contains(sp))
			continue;
		starterPrewarmList.push_back(sp);
		if(!sp->IsLoaded())
			RequestRemoteSprite(sp, 0);
	}
	starterPrewarmTotal = static_cast<uint32_t>(starterPrewarmList.size());
	if(starterPrewarmTotal == 0)
		starterPrewarmDone = true;
}



bool SpriteLoadManager::StepStarterPrewarm(uint32_t frameBudgetMs)
{
	if(starterPrewarmDone)
		return true;

	DrainRemoteCallbacks(frameBudgetMs, 4);

	uint32_t loaded = 0;
	uint32_t resolved = 0;
	for(const Sprite *sp : starterPrewarmList)
	{
		if(!sp)
		{
			++resolved;
			continue;
		}
		if(sp->IsLoaded())
		{
			++loaded;
			++resolved;
		}
		else if(remoteFailedAt.contains(sp))
		{
			++resolved;
		}
	}
	starterPrewarmLoaded = loaded;
	starterPrewarmElapsedMs = SDL_GetTicks() - starterPrewarmStartMs;

	if(resolved >= starterPrewarmTotal || starterPrewarmElapsedMs >= STARTER_PREWARM_TIMEOUT_MS)
	{
		starterPrewarmDone = true;
		return true;
	}
	return false;
}



void SpriteLoadManager::GetStarterPrewarmStats(uint32_t &loadedOut, uint32_t &totalOut, uint32_t &elapsedMsOut)
{
	loadedOut = starterPrewarmLoaded;
	totalOut = starterPrewarmTotal;
	elapsedMsOut = starterPrewarmElapsedMs;
}



extern "C" EMSCRIPTEN_KEEPALIVE void esLogBootPerfWindow(uint32_t fontPrewarmMs)
{
	if(bootPerfSummaryEmitted)
		return;
	bootPerfSummaryEmitted = true;
	const uint32_t lazyMs = Font::LazyGlyphRasterMs();
	const uint32_t lazyCount = Font::LazyGlyphRasterCount();
	EM_ASM({
		console.log('[ES-BootPerf] engine15s'
			+ ' remoteSprites=' + $0
			+ ' decodeMask=' + $1 + 'ms'
			+ ' gpuUpload=' + $2 + 'ms'
			+ ' fontPrewarm=' + $3 + 'ms'
			+ ' starterPrewarm=' + $6 + 'ms(' + $7 + '/' + $8 + ')'
			+ ' lazyGlyph=' + $4 + 'ms(' + $5 + 'ch)');
	}, bootPerfSpriteCount, bootPerfDecodeMaskMs, bootPerfUploadMs, fontPrewarmMs, lazyMs, lazyCount,
		starterPrewarmElapsedMs, starterPrewarmLoaded, starterPrewarmTotal);
}



void SpriteLoadManager::PreloadSystemNeighbors(const System *sys, bool landedOnly)
{
	if(!sys)
		return;
	auto EnqueuePrefetch = [](const Sprite *sp, int priority) {
		if(!sp || sp->IsLoaded())
			return;
		if(deferredPrefetchSet.insert(sp).second)
			deferredPrefetchQueue.emplace_back(sp, priority);
	};
	auto PrefetchSystem = [landedOnly, &EnqueuePrefetch](const System *s, int priority) {
		if(!s)
			return;
		for(const auto &obj : s->Objects())
		{
			if(const Sprite *sp = obj.GetSprite())
			{
				if(priority == 0 && landedOnly)
					RequestRemoteSprite(sp, 0);
				else
					EnqueuePrefetch(sp, priority);
			}
			// Only prefetch planet landscape images for the active system (priority 0).
			if(priority == 0)
			{
				if(const Planet *p = obj.GetPlanet())
				{
					if(const Sprite *land = p->Landscape())
					{
						if(landedOnly)
							RequestRemoteSprite(land, 0);
						else
							EnqueuePrefetch(land, 0);
					}
				}
			}
		}
		if(priority == 0 && !landedOnly)
		{
			for(const auto &ast : s->Asteroids())
			{
				if(const Minable *type = ast.Type())
					EnqueuePrefetch(type->GetSprite(), 0);
				else if(!ast.Name().empty())
					EnqueuePrefetch(SpriteSet::Get("asteroid/" + ast.Name() + "/spin"), 0);
			}
			for(const auto &fleetEvent : s->Fleets())
			{
				const Fleet *fleet = fleetEvent.Get();
				if(!fleet)
					continue;
				for(const auto &variant : fleet->Variants())
					for(const Ship *ship : variant.Ships())
						if(ship)
							EnqueuePrefetch(ship->GetSprite(), 1);
			}
		}
	};
	PrefetchSystem(sys, 0);
	if(!landedOnly)
	{
		for(const System *neighbor : sys->Links())
			PrefetchSystem(neighbor, 1);
	}
}
#endif

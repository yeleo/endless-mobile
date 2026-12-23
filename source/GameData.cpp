/* GameData.cpp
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

#include "GameData.h"

#include "audio/Audio.h"
#include "shader/BatchShader.h"
#include "CategoryList.h"
#include "Color.h"
#include "Command.h"
#include "ConditionsStore.h"
#include "Conversation.h"
#include "CrashState.h"
#include "DataNode.h"
#include "DataWriter.h"
#include "Effect.h"
#include "Files.h"
#include "shader/FillShader.h"
#include "Fleet.h"
#include "shader/FogShader.h"
#include "text/FontSet.h"
#include "FormationPattern.h"
#include "Galaxy.h"
#include "GameEvent.h"
#include "GamePad.h"
#include "Government.h"
#include "Hazard.h"
#include "InputMode.h"
#include "image/ImageFileData.h"
#include "image/ImageSet.h"
#include "Interface.h"
#include "shader/LineShader.h"
#include "image/MaskManager.h"
#include "Minable.h"
#include "Mission.h"
#include "audio/Music.h"
#include "News.h"
#include "Outfit.h"
#include "shader/OutlineShader.h"
#include "Person.h"
#include "Phrase.h"
#include "Planet.h"
#include "Plugin.h"
#include "PluginManager.h"
#include "shader/PointerShader.h"
#include "Politics.h"
#include "Random.h"
#include "RenderBuffer.h"
#include "shader/RingShader.h"
#include "Ship.h"
#include "image/Sprite.h"
#include "image/SpriteLoadManager.h"

#ifdef __EMSCRIPTEN__
#include "Logger.h"
#include <cctype>
#include <fstream>
#include <sstream>
#endif
#include "shader/SpriteShader.h"
#include "shader/StarField.h"
#include "StartConditions.h"
#include "StellarObjectSpriteData.h"
#include "System.h"
#include "TaskQueue.h"
#include "test/Test.h"
#include "test/TestData.h"
#include "UniverseObjects.h"
#include <chrono>
#ifdef __EMSCRIPTEN__
#include <emscripten.h>
#endif
#include "UiRectShader.h"

#include <algorithm>
#include <cassert>
#include <filesystem>
#include <queue>
#include <ranges>
#include <unordered_map>
#include <utility>
#include <vector>

using namespace std;

namespace {
	UniverseObjects objects;
	Set<Fleet> defaultFleets;
	Set<Government> defaultGovernments;
	Set<Planet> defaultPlanets;
	Set<System> defaultSystems;
	Set<Galaxy> defaultGalaxies;
	Set<Shop<Ship>> defaultShipSales;
	Set<Shop<Outfit>> defaultOutfitSales;
	Set<Wormhole> defaultWormholes;
	Set<Person> defaultPersons;
	TextReplacements defaultSubstitutions;

	const Gamerules *activeGamerules = nullptr;

	Politics politics;

	StarField background;

	vector<filesystem::path> sources;

	MaskManager maskManager;

	const Government *playerGovernment = nullptr;
	map<const System *, map<string, int>> purchases;

	ConditionsStore globalConditions;
	bool isDirty = false;
	bool hasOrbitalDate = false;
	int currentOrbitalDay = 0;

	void LoadPlugin(TaskQueue &queue, const filesystem::path &path)
	{
		const auto *plugin = PluginManager::Load(path);
		if(!plugin)
			return;

		if(plugin->enabled)
			sources.push_back(path);

		// Load the icon for the plugin, if any.
		auto icon = make_shared<ImageSet>(plugin->name);

		// Try adding all the possible icon variants.
		for(const string &extension : ImageBuffer::ImageExtensions())
		{
			filesystem::path iconPath = path / ("icon" + extension);
			if(Files::Exists(iconPath))
			{
				icon->Add(iconPath);
				break;
			}
		}
		for(const string &extension : ImageBuffer::ImageExtensions())
		{
			filesystem::path iconPath = path / ("icon@2x" + extension);
			if(Files::Exists(iconPath))
			{
				icon->Add(iconPath);
				break;
			}
		}

		if(!icon->IsEmpty())
		{
			icon->ValidateFrames();
			SpriteLoadManager::LoadSprite(queue, icon);
		}
	}

	const char *const FONT_TTF_NAME = "Ubuntu-Regular.ttf";
	const char *const FONT_CJK_NAME = "SourceHanSansCN-Regular.otf";
}



shared_future<void> GameData::BeginLoad(TaskQueue &queue, const PlayerInfo &player,
		bool onlyLoadData, bool debugMode, bool preventUpload)
{
	if(preventUpload)
		SpriteLoadManager::PreventSpriteUpload();
	SpriteLoadManager::FindDeferredFolders();

	// Initialize the list of "source" folders based on any active plugins.
	LoadSources(queue);

	if(!onlyLoadData)
	{
		queue.Run([&queue] {
			SpriteLoadManager::Init(queue, FindImages());
			// Generate a catalog of music files.
			Music::Init(sources);
		});
	}

	return objects.Load(queue, sources, player, &globalConditions, debugMode);
}



void GameData::FinishLoading()
{
	// Store the current state, to revert back to later.
	defaultFleets = objects.fleets;
	defaultGovernments = objects.governments;
	defaultPlanets = objects.planets;
	defaultSystems = objects.systems;
	defaultGalaxies = objects.galaxies;
	defaultShipSales = objects.shipSales;
	defaultOutfitSales = objects.outfitSales;
	defaultWormholes = objects.wormholes;
	defaultPersons = objects.persons;
	defaultSubstitutions = objects.substitutions;

	activeGamerules = objects.gamerulesPresets.Get("Default");
	playerGovernment = objects.governments.Get("Escort");

	politics.Reset();
	background.FinishLoading();
	isDirty = false;
}



void GameData::CheckReferences()
{
	objects.CheckReferences();
}



void GameData::LoadSettings()
{
	// If there is no user-defined config, then set some defaults
	if(!Files::Exists(Files::Config() / "keys.txt"))
	{
		Command::SetGesture(Command::STOP, Gesture::CARET_DOWN);
		Command::SetGesture(Command::BOARD, Gesture::CARET_UP);
		Command::SetGesture(Command::GATHER, Gesture::CIRCLE);
		Command::SetGesture(Command::HOLD_POSITION, Gesture::X);

		Command::SetControllerButton(Command::LAND, SDL_CONTROLLER_BUTTON_A);
		Command::SetControllerButton(Command::HAIL, SDL_CONTROLLER_BUTTON_B);
		Command::SetControllerButton(Command::SCAN, SDL_CONTROLLER_BUTTON_X);
		Command::SetControllerButton(Command::JUMP, SDL_CONTROLLER_BUTTON_Y);
		Command::SetControllerButton(Command::INFO, SDL_CONTROLLER_BUTTON_BACK);
		Command::SetControllerButton(Command::MENU, SDL_CONTROLLER_BUTTON_GUIDE);
		Command::SetControllerButton(Command::MAP, SDL_CONTROLLER_BUTTON_START);
		Command::SetControllerButton(Command::STOP, SDL_CONTROLLER_BUTTON_LEFTSTICK);
		Command::SetControllerButton(Command::NEAREST_ASTEROID, SDL_CONTROLLER_BUTTON_RIGHTSTICK);
		Command::SetControllerButton(Command::SELECT, SDL_CONTROLLER_BUTTON_RIGHTSHOULDER);
		Command::SetControllerButton(Command::DEPLOY, SDL_CONTROLLER_BUTTON_DPAD_UP);
		Command::SetControllerButton(Command::BOARD, SDL_CONTROLLER_BUTTON_DPAD_DOWN);
		Command::SetControllerButton(Command::CLOAK, SDL_CONTROLLER_BUTTON_DPAD_LEFT);
		Command::SetControllerButton(Command::FASTFORWARD, SDL_CONTROLLER_BUTTON_DPAD_RIGHT);

		Command::SetControllerTrigger(Command::TARGET, SDL_CONTROLLER_AXIS_RIGHTX, false);
		Command::SetControllerTrigger(Command::NEAREST, SDL_CONTROLLER_AXIS_RIGHTX, true);
		Command::SetControllerTrigger(Command::PRIMARY, SDL_CONTROLLER_AXIS_TRIGGERLEFT, true);
		Command::SetControllerTrigger(Command::SECONDARY, SDL_CONTROLLER_AXIS_TRIGGERRIGHT, true);
	}
	
	// Load the key settings.
	Command::LoadSettings(Files::Resources() / "keys.txt");
	Command::LoadSettings(Files::Config() / "keys.txt");
	
	GamePad::Init();
}



void GameData::LoadShaders()
{
	// The found shader files. The first element is the vertex shader,
	// the second is the fragment shader.
	map<string, pair<string, string>> loaded;
	// The paths to standard fonts.
	vector<filesystem::path> fontPaths14 = {Files::Data() / FONT_TTF_NAME, Files::Data() / FONT_CJK_NAME};
	vector<filesystem::path> fontPaths18 = {Files::Data() / FONT_TTF_NAME, Files::Data() / FONT_CJK_NAME};
	for(const filesystem::path &source : sources)
	{
		filesystem::path base = source / "shaders";
		if(Files::Exists(base))
			for(filesystem::path shaderFile : Files::RecursiveList(base))
			{
				filesystem::path shader = shaderFile;
#ifdef ES_GLES
				// Allow specifying different shaders for GL and GLES.
				// In this case, only the appropriate shader is loaded.
				if(shaderFile.extension() == ".gles")
					shader = shader.parent_path() / shader.stem();
#else
				if(shaderFile.extension() == ".gl")
					shader = shader.parent_path() / shader.stem();
#endif
				string name = (shader.parent_path() / shader.stem()).lexically_relative(base).generic_string();
				if(shader.extension() == ".vert")
					loaded[name].first = shaderFile.string();
				else if(shader.extension() == ".frag")
					loaded[name].second = shaderFile.string();
			}
		filesystem::path fontCandidate = source / FONT_TTF_NAME;
		if(Files::Exists(fontCandidate))
		{
			fontPaths14[0] = fontCandidate;
			fontPaths18[0] = fontCandidate;
		}
		fontCandidate = source / FONT_CJK_NAME;
		if(Files::Exists(fontCandidate))
		{
			fontPaths14[1] = fontCandidate;
			fontPaths18[1] = fontCandidate;
		}
	}

	// If there is both a fragment and a vertex shader available,
	// it can be turned into a shader object.
	for(const auto &[key, s] : loaded)
		if(!s.first.empty() && !s.second.empty())
			objects.shaders.Get(key)->Load(Files::Read(s.first).c_str(), Files::Read(s.second).c_str());

	FillShader::Init();
	FogShader::Init();
	LineShader::Init();
	OutlineShader::Init();
	PointerShader::Init();
	RingShader::Init();
	SpriteShader::Init();
	BatchShader::Init();
	RenderBuffer::Init();
	
	UiRectShader::Init(
		// Race condition. Gamedata may not be available yet.
		// *GameData::Colors().Get("medium"),
		// *GameData::Colors().Get("dim"),
		// *GameData::Colors().Get("bright")
		Color(.5), Color(.25), Color(.75)
	);

	FontSet::Add(fontPaths14, 14);
	FontSet::Add(fontPaths14, 16);
	FontSet::Add(fontPaths18, 18);

	background.Init(16384, 4096);
}



double GameData::GetProgress()
{
	return min({SpriteLoadManager::Progress(), Audio::GetProgress(), objects.GetProgress()});
}



bool GameData::IsLoaded()
{
	return GetProgress() == 1.;
}



// Get the list of resource sources (i.e. plugin folders).
const vector<filesystem::path> &GameData::Sources()
{
	return sources;
}



// Get a reference to the UniverseObjects object.
UniverseObjects &GameData::Objects()
{
	return objects;
}



// Revert any changes that have been made to the universe.
void GameData::Revert()
{
#ifdef __EMSCRIPTEN__
	const auto t0 = chrono::steady_clock::now();
	const bool didRevert = isDirty;
#endif
	if(isDirty)
	{
		objects.fleets.Revert(defaultFleets);
		objects.governments.Revert(defaultGovernments);
		objects.planets.Revert(defaultPlanets);
		objects.systems.Revert(defaultSystems);
		objects.galaxies.Revert(defaultGalaxies);
		objects.shipSales.Revert(defaultShipSales);
		objects.outfitSales.Revert(defaultOutfitSales);
		objects.wormholes.Revert(defaultWormholes);
		objects.persons.Revert(defaultPersons);
		objects.substitutions.Revert(defaultSubstitutions);

		for(auto &it : objects.persons)
			it.second.Restore();

		isDirty = false;
	}
	hasOrbitalDate = false;
	currentOrbitalDay = 0;

	activeGamerules = objects.gamerulesPresets.Get("Default");

	politics.Reset();
	purchases.clear();
#ifdef __EMSCRIPTEN__
	const double revertMs = chrono::duration<double, milli>(
		chrono::steady_clock::now() - t0).count();
	EM_ASM({
		var g = (typeof globalThis !== 'undefined') ? globalThis
			: ((typeof GameGlobal !== 'undefined') ? GameGlobal : (typeof window !== 'undefined' ? window : null));
		if (g) {
			var s = g.__esPerfStats || (g.__esPerfStats = {});
			s.lastRevertMs = $0;
			s.lastRevertSkipped = ($1 !== 0);
			s.revertCalls = (s.revertCalls || 0) + 1;
			if ($1 === 0) s.revertFullCount = (s.revertFullCount || 0) + 1;
			else s.revertSkipCount = (s.revertSkipCount || 0) + 1;
		}
	}, revertMs, didRevert ? 0 : 1);
#endif
}



void GameData::SetDate(const Date &date)
{
	isDirty = true;
	// Lazy orbital update: record the global day and let System::Objects()
	// recompute positions only for systems that are actually accessed.
	currentOrbitalDay = date.DaysSinceEpoch();
	hasOrbitalDate = true;
	politics.ResetDaily();
}



bool GameData::HasOrbitalDate() noexcept
{
	return hasOrbitalDate;
}



int GameData::CurrentOrbitalDay() noexcept
{
	return currentOrbitalDay;
}



void GameData::ReadEconomy(const DataNode &node)
{
	if(!node.Size() || node.Token(0) != "economy")
		return;

	isDirty = true;
	vector<string> headings;
	for(const DataNode &child : node)
	{
		const string &key = child.Token(0);
		if(key == "purchases")
		{
			for(const DataNode &grand : child)
				if(grand.Size() >= 3 && grand.Value(2))
					purchases[Systems().Get(grand.Token(0))][grand.Token(1)] += grand.Value(2);
		}
		else if(key == "system")
		{
			headings.clear();
			for(int index = 1; index < child.Size(); ++index)
				headings.push_back(child.Token(index));
		}
		else
		{
			System &system = *objects.systems.Get(key);

			int index = 0;
			for(const string &commodity : headings)
				system.SetSupply(commodity, child.Value(++index));
		}
	}
}



void GameData::WriteEconomy(DataWriter &out)
{
	out.Write("economy");
	out.BeginChild();
	{
		// Write each system and the commodity quantities purchased there.
		if(!purchases.empty())
		{
			out.Write("purchases");
			out.BeginChild();
			using Purchase = pair<const System *const, map<string, int>>;
			WriteSorted(purchases,
				[](const Purchase *lhs, const Purchase *rhs)
					{ return lhs->first->TrueName() < rhs->first->TrueName(); },
				[&out](const Purchase &pit)
				{
					// Write purchases for all systems, even ones from removed plugins.
					for(const auto &cit : pit.second)
						out.Write(pit.first->TrueName(), cit.first, cit.second);
				});
			out.EndChild();
		}
		// Write the "header" row.
		out.WriteToken("system");
		for(const auto &cit : GameData::Commodities())
			out.WriteToken(cit.name);
		out.Write();

		// Write the per-system data for all systems that are either known-valid, or non-empty.
		for(const auto &sit : GameData::Systems())
		{
			if(!sit.second.IsValid() && !sit.second.HasTrade())
				continue;

			out.WriteToken(sit.second.TrueName());
			for(const auto &cit : GameData::Commodities())
				out.WriteToken(static_cast<int>(sit.second.Supply(cit.name)));
			out.Write();
		}
	}
	out.EndChild();
}



void GameData::StepEconomy()
{
	isDirty = true;
	// First, apply any purchases the player made. These are deferred until now
	// so that prices will not change as you are buying or selling goods.
	for(const auto &pit : purchases)
	{
		System &system = const_cast<System &>(*pit.first);
		for(const auto &cit : pit.second)
			system.SetSupply(cit.first, system.Supply(cit.first) - cit.second);
	}
	purchases.clear();

	// Fast flat-array economy step: avoids ~30,000 std::map<string> lookups and
	// ~9,600 redundant std::erf() calls per hyperspace jump.
	const auto &commodities = Commodities();
	const size_t numCommodities = commodities.size();
	if(!numCommodities)
		return;

	const size_t numSystems = objects.systems.size();
	static constexpr double KEEP = .89;
	static constexpr double EXPORT = .10;
	static constexpr double VOLUME = 2000.;

	unordered_map<const System *, size_t> sysIndex;
	sysIndex.reserve(numSystems);
	vector<System *> sysList;
	sysList.reserve(numSystems);
	for(auto &it : objects.systems)
	{
		sysIndex.emplace(&it.second, sysList.size());
		sysList.push_back(&it.second);
	}

	const size_t totalSlots = numSystems * numCommodities;
	vector<double> exports(totalSlots, 0.);
	vector<double> supplies(totalSlots, 0.);
	vector<System::Price *> pricePtrs(totalSlots, nullptr);

	// Pass 1: local production & export calculation (no std::map::find, no erf).
	for(size_t i = 0; i < numSystems; ++i)
	{
		System &sys = *sysList[i];
		const size_t base = i * numCommodities;
		for(auto &[name, p] : sys.trade)
		{
			size_t c = numCommodities;
			for(size_t k = 0; k < numCommodities; ++k)
				if(commodities[k].name == name)
				{
					c = k;
					break;
				}
			if(c >= numCommodities)
			{
				p.exports = EXPORT * p.supply;
				p.supply *= KEEP;
				p.supply += Random::Normal() * VOLUME;
				p.dirty = true;
				continue;
			}
			const double expVal = EXPORT * p.supply;
			const double supVal = p.supply * KEEP + Random::Normal() * VOLUME;
			p.exports = expVal;
			p.supply = supVal;
			p.dirty = true;
			exports[base + c] = expVal;
			supplies[base + c] = supVal;
			pricePtrs[base + c] = &p;
		}
	}

	// Pass 2: distribute neighbor exports using contiguous indexed arrays.
	for(size_t i = 0; i < numSystems; ++i)
	{
		const auto &links = sysList[i]->links;
		if(links.empty())
			continue;
		const size_t base = i * numCommodities;
		for(const System *neighbor : links)
		{
			const size_t linkCount = neighbor->links.size();
			if(!linkCount)
				continue;
			auto nit = sysIndex.find(neighbor);
			if(nit == sysIndex.end())
				continue;
			const double invLinks = 1. / static_cast<double>(linkCount);
			const size_t nBase = nit->second * numCommodities;
			for(size_t c = 0; c < numCommodities; ++c)
				supplies[base + c] += exports[nBase + c] * invLinks;
		}
	}

	// Pass 3: write back final supply and leave erf() lazy until Trade() reads price.
	for(size_t k = 0; k < totalSlots; ++k)
		if(pricePtrs[k])
		{
			pricePtrs[k]->supply = supplies[k];
			pricePtrs[k]->dirty = true;
		}
}



void GameData::AddPurchase(const System &system, const string &commodity, int tons)
{
	if(tons < 0)
		purchases[&system][commodity] += tons;
}



// Apply the given change to the universe.
void GameData::Change(const DataNode &node, PlayerInfo &player)
{
	isDirty = true;
	objects.Change(node, player);
}



// Update the neighbor lists and other information for all the systems.
// This must be done any time that a change creates or moves a system.
void GameData::UpdateSystems()
{
	isDirty = true;
	objects.UpdateSystems();
}



void GameData::RecomputeWormholeRequirements()
{
	isDirty = true;
	objects.RecomputeWormholeRequirements();
}



void GameData::AddJumpRange(double neighborDistance)
{
	isDirty = true;
	objects.neighborDistances.insert(neighborDistance);
}



// Re-activate any special persons that were created previously but that are
// still alive.
void GameData::ResetPersons()
{
	isDirty = true;
	for(auto &it : objects.persons)
		it.second.ClearPlacement();
}



// Mark all persons in the given list as dead.
void GameData::DestroyPersons(vector<string> &names)
{
	isDirty = true;
	for(const string &name : names)
		objects.persons.Get(name)->Destroy();
}



void GameData::HandleEvent(const ShipEvent &event)
{
	isDirty = true;
	for(Person &person : objects.persons | views::values)
		if(person.Do(event))
			break;
}



const Set<Color> &GameData::Colors()
{
	return objects.colors;
}



const Set<Swizzle> &GameData::Swizzles()
{
	return objects.swizzles;
}



const Set<Confusion> &GameData::Confusions()
{
	return objects.confusions;
}



const Set<Conversation> &GameData::Conversations()
{
	return objects.conversations;
}



const Set<Effect> &GameData::Effects()
{
	return objects.effects;
}



const Set<GameEvent> &GameData::Events()
{
	return objects.events;
}



const Set<Fleet> &GameData::Fleets()
{
	return objects.fleets;
}



const Set<FormationPattern> &GameData::Formations()
{
	return objects.formations;
}



const Set<Galaxy> &GameData::Galaxies()
{
	return objects.galaxies;
}



const Set<Government> &GameData::Governments()
{
	return objects.governments;
}



const Set<Hazard> &GameData::Hazards()
{
	return objects.hazards;
}



const Set<Interface> &GameData::Interfaces()
{
	return objects.interfaces;
}



const Set<Message::Category> &GameData::MessageCategories()
{
	return objects.messageCategories;
}



const Set<Message> &GameData::Messages()
{
	return objects.messages;
}



const Set<Minable> &GameData::Minables()
{
	return objects.minables;
}



const Set<Mission> &GameData::Missions()
{
	return objects.missions;
}



const Set<News> &GameData::SpaceportNews()
{
	return objects.news;
}



const Set<Outfit> &GameData::Outfits()
{
	return objects.outfits;
}



const Set<Shop<Outfit>> &GameData::Outfitters()
{
	return objects.outfitSales;
}



const Set<Person> &GameData::Persons()
{
	return objects.persons;
}



const Set<Phrase> &GameData::Phrases()
{
	return objects.phrases;
}



const Set<Planet> &GameData::Planets()
{
	return objects.planets;
}



const Set<Shader> &GameData::Shaders()
{
	return objects.shaders;
}



const Set<Ship> &GameData::Ships()
{
	return objects.ships;
}



const Set<Test> &GameData::Tests()
{
	return objects.tests;
}



const Set<TestData> &GameData::TestDataSets()
{
	return objects.testDataSets;
}



ConditionsStore &GameData::GlobalConditions()
{
	return globalConditions;
}



const Set<Shop<Ship>> &GameData::Shipyards()
{
	return objects.shipSales;
}



const Set<System> &GameData::Systems()
{
	return objects.systems;
}



const Set<Wormhole> &GameData::Wormholes()
{
	return objects.wormholes;
}



const Set<Gamerules> &GameData::GamerulesPresets()
{
	return objects.gamerulesPresets;
}



const std::set<std::string> &GameData::UniverseWormholeRequirements()
{
	return objects.universeWormholeRequirements;
}



const Government *GameData::PlayerGovernment()
{
	return playerGovernment;
}



Politics &GameData::GetPolitics()
{
	return politics;
}



const vector<StartConditions> &GameData::StartOptions()
{
	return objects.startConditions;
}



const vector<Trade::Commodity> &GameData::Commodities()
{
	return objects.trade.Commodities();
}



const vector<Trade::Commodity> &GameData::SpecialCommodities()
{
	return objects.trade.SpecialCommodities();
}



const StellarObjectSpriteData &GameData::ObjectSpriteData(const Sprite *sprite)
{
	static const StellarObjectSpriteData EMPTY;
	auto it = objects.objectSpriteData.find(sprite);
	return (it == objects.objectSpriteData.end() ? EMPTY : it->second);
}



// Strings for combat rating levels, etc.
const string &GameData::Rating(const string &type, int level)
{
	static const string EMPTY;
	auto it = objects.ratings.find(type);
	if(it == objects.ratings.end() || it->second.empty())
		return EMPTY;

	level = max(0, min<int>(it->second.size() - 1, level));
	return it->second[level];
}



// Collections for ship, bay type, outfit, and other categories.
const CategoryList &GameData::GetCategory(const CategoryType type)
{
	return objects.categories[type];
}



const StarField &GameData::Background()
{
	return background;
}



void GameData::StepBackground(const Point &vel, double zoom)
{
	background.Step(vel, zoom);
}



const Point &GameData::GetBackgroundPosition()
{
	return background.Position();
}



void GameData::SetBackgroundPosition(const Point &position)
{
	background.SetPosition(position);
}



void GameData::SetHaze(const Sprite *sprite, bool allowAnimation)
{
	background.SetHaze(sprite, allowAnimation);
}



const Sprite *GameData::GetHaze()
{
	return background.GetHaze();
}



const string &GameData::Tooltip(const string &label)
{
	static const string EMPTY;
	const string suffix = InputMode::Suffix();
	auto findTip = [&](const string &key) -> map<string, string>::const_iterator {
		if(!suffix.empty())
		{
			auto vit = objects.tooltips.find(key + suffix);
			if(vit != objects.tooltips.end())
				return vit;
		}
		return objects.tooltips.find(key);
	};

	auto it = findTip(label);
	// Special case: the "cost" and "sells for" labels include the percentage of
	// the full price, so they will not match exactly.
	if(it == objects.tooltips.end() && label.starts_with("cost"))
		it = findTip("cost:");
	if(it == objects.tooltips.end() && label.starts_with("sells for"))
		it = findTip("sells for:");
	if(it == objects.tooltips.end())
		return EMPTY;

	// Avoid touching display label / display name entries.
	if(label.starts_with("display label:") || label.starts_with("display name:"))
		return it->second;

	const string &raw = it->second;
	if(raw.find('<') == string::npos)
		return raw;

	static map<pair<uint8_t, string>, string> cache;
	pair<uint8_t, string> cacheKey(static_cast<uint8_t>(InputMode::Current()), label);
	auto cit = cache.find(cacheKey);
	if(cit != cache.end())
		return cit->second;
	return cache.emplace(std::move(cacheKey), Command::ReplaceNamesWithKeys(raw)).first->second;
}



string GameData::HelpMessage(const string &name)
{
	static const string EMPTY;
	const string suffix = InputMode::Suffix();
	if(!suffix.empty())
	{
		auto vit = objects.helpMessages.find(name + suffix);
		if(vit != objects.helpMessages.end())
			return Command::ReplaceNamesWithKeys(vit->second);
	}
	auto it = objects.helpMessages.find(name);
	return Command::ReplaceNamesWithKeys(it == objects.helpMessages.end() ? EMPTY : it->second);
}



const map<string, string> &GameData::HelpTemplates()
{
	return objects.helpMessages;
}



MaskManager &GameData::GetMaskManager()
{
	return maskManager;
}



const TextReplacements &GameData::GetTextReplacements()
{
	return objects.substitutions;
}



const Gamerules &GameData::GetGamerules()
{
	if(!activeGamerules)
		activeGamerules = objects.gamerulesPresets.Get("Default");

	return *activeGamerules;
}



void GameData::SetGamerules(const Gamerules *gamerules)
{
	activeGamerules = gamerules;
}



const Gamerules &GameData::DefaultGamerules()
{
	return *(objects.gamerulesPresets.Get("Default"));
}



void GameData::LoadSources(TaskQueue &queue)
{
	sources.clear();
	sources.push_back(Files::Resources());

	vector<filesystem::path> globalPlugins = Files::ListDirectories(Files::GlobalPlugins());
	for(const auto &path : globalPlugins)
		if(PluginManager::IsPlugin(path))
			LoadPlugin(queue, path);
	// Load unzipped plugins first to give them precedence, then load the zipped plugins.
	globalPlugins = Files::List(Files::GlobalPlugins());
	for(const auto &path : globalPlugins)
		if(path.extension() == ".zip" && PluginManager::IsPlugin(path))
			LoadPlugin(queue, path);

	vector<filesystem::path> localPlugins = Files::ListDirectories(Files::UserPlugins());
	for(const auto &path : localPlugins)
		if(PluginManager::IsPlugin(path))
			LoadPlugin(queue, path);
	localPlugins = Files::List(Files::UserPlugins());
	for(const auto &path : localPlugins)
		if(path.extension() == ".zip" && PluginManager::IsPlugin(path))
			LoadPlugin(queue, path);
}



#ifdef __EMSCRIPTEN__
namespace {
	struct ManifestCursor {
		const string &s;
		size_t i = 0;

		void SkipWs() {
			while(i < s.size() && isspace(static_cast<unsigned char>(s[i])))
				++i;
		}
		bool Consume(char c) {
			SkipWs();
			if(i < s.size() && s[i] == c) {
				++i;
				return true;
			}
			return false;
		}
		bool ParseString(string &out) {
			SkipWs();
			if(i >= s.size() || s[i] != '"')
				return false;
			++i;
			out.clear();
			while(i < s.size()) {
				char c = s[i++];
				if(c == '"')
					return true;
				if(c == '\\' && i < s.size()) {
					char esc = s[i++];
					switch(esc) {
						case '"': out.push_back('"'); break;
						case '\\': out.push_back('\\'); break;
						case '/': out.push_back('/'); break;
						case 'b': out.push_back('\b'); break;
						case 'f': out.push_back('\f'); break;
						case 'n': out.push_back('\n'); break;
						case 'r': out.push_back('\r'); break;
						case 't': out.push_back('\t'); break;
						case 'u':
							if(i + 4 <= s.size()) {
								unsigned cp = 0;
								for(int k = 0; k < 4; ++k) {
									char h = s[i++];
									cp <<= 4;
									if(h >= '0' && h <= '9') cp |= (h - '0');
									else if(h >= 'a' && h <= 'f') cp |= (h - 'a' + 10);
									else if(h >= 'A' && h <= 'F') cp |= (h - 'A' + 10);
								}
								if(cp < 0x80) out.push_back(static_cast<char>(cp));
								else if(cp < 0x800) {
									out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
									out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
								} else {
									out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
									out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
									out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
								}
							}
							break;
						default: out.push_back(esc); break;
					}
				} else {
					out.push_back(c);
				}
			}
			return false;
		}
		bool ParseInt(int &out) {
			SkipWs();
			bool neg = false;
			if(i < s.size() && s[i] == '-') {
				neg = true;
				++i;
			}
			if(i >= s.size() || !isdigit(static_cast<unsigned char>(s[i])))
				return false;
			long long val = 0;
			while(i < s.size() && isdigit(static_cast<unsigned char>(s[i]))) {
				val = val * 10 + (s[i++] - '0');
			}
			out = static_cast<int>(neg ? -val : val);
			return true;
		}
		void SkipValue() {
			SkipWs();
			if(i >= s.size()) return;
			char c = s[i];
			if(c == '"') {
				string tmp;
				ParseString(tmp);
			} else if(c == '{') {
				++i;
				if(Consume('}')) return;
				while(i < s.size()) {
					string k;
					if(!ParseString(k) || !Consume(':')) break;
					SkipValue();
					if(!Consume(',')) { Consume('}'); break; }
				}
			} else if(c == '[') {
				++i;
				if(Consume(']')) return;
				while(i < s.size()) {
					SkipValue();
					if(!Consume(',')) { Consume(']'); break; }
				}
			} else {
				while(i < s.size() && s[i] != ',' && s[i] != '}' && s[i] != ']' && !isspace(static_cast<unsigned char>(s[i])))
					++i;
			}
		}
	};
}
#endif



map<string, shared_ptr<ImageSet>> GameData::FindImages()
{
	map<string, shared_ptr<ImageSet>> images;
	for(const auto &source : sources)
	{
		// All names will only include the portion of the path that comes after
		// this directory prefix.
		filesystem::path directoryPath = source / "images";

#ifdef __EMSCRIPTEN__
		// Zero-scan mode: only scan the tiny local core UI directories (if present),
		// then merge all remote sprites from asset_index.json.
		size_t localCount = 0;
		for(const char *sub : {"_menu", "ui"})
		{
			filesystem::path coreSub = directoryPath / sub;
			error_code ec;
			if(!filesystem::exists(coreSub, ec) || ec)
				continue;
			vector<filesystem::path> imageFiles = Files::RecursiveList(coreSub);
			for(auto &path : imageFiles)
				if(ImageSet::IsImage(path))
				{
					ImageFileData data(path, directoryPath);
					shared_ptr<ImageSet> &imageSet = images[data.name];
					if(!imageSet)
						imageSet.reset(new ImageSet(data.name));
					imageSet->Add(std::move(data));
					++localCount;
				}
		}

		filesystem::path indexPath = source / "asset_index.json";
		error_code indexEc;
		if(filesystem::exists(indexPath, indexEc) && !indexEc)
		{
			ifstream ifs(indexPath);
			ostringstream oss;
			oss << ifs.rdbuf();
			const string json = oss.str();
			ManifestCursor cur{json};
			size_t remoteSprites = 0;
			size_t remoteFrames = 0;

			if(cur.Consume('{'))
			{
				while(true)
				{
					string topKey;
					if(!cur.ParseString(topKey) || !cur.Consume(':'))
						break;
					if(topKey == "sprites" && cur.Consume('{'))
					{
						while(true)
						{
							if(cur.Consume('}'))
								break;
							string spriteName;
							if(!cur.ParseString(spriteName) || !cur.Consume(':') || !cur.Consume('{'))
								break;
							int w = 0, h = 0;
							vector<pair<string, string>> frames;
							while(true)
							{
								if(cur.Consume('}'))
									break;
								string field;
								if(!cur.ParseString(field) || !cur.Consume(':'))
									break;
								if(field == "w")
									cur.ParseInt(w);
								else if(field == "h")
									cur.ParseInt(h);
								else if(field == "frames" && cur.Consume('['))
								{
									while(true)
									{
										if(cur.Consume(']'))
											break;
										if(!cur.Consume('{'))
											break;
										string rel, url;
										while(true)
										{
											if(cur.Consume('}'))
												break;
											string fk;
											if(!cur.ParseString(fk) || !cur.Consume(':'))
												break;
											if(fk == "rel")
												cur.ParseString(rel);
											else if(fk == "url")
												cur.ParseString(url);
											else
												cur.SkipValue();
											cur.Consume(',');
										}
										if(!rel.empty() && !url.empty())
											frames.emplace_back(std::move(rel), std::move(url));
										cur.Consume(',');
									}
								}
								else
									cur.SkipValue();
								cur.Consume(',');
							}

							shared_ptr<ImageSet> &imageSet = images[spriteName];
							if(!imageSet)
								imageSet.reset(new ImageSet(spriteName));
							imageSet->SetManifestDimensions(w, h);
							bool addedRemote = false;
							for(const auto &[rel, url] : frames)
							{
								filesystem::path fullPath = source / rel;
								error_code ec;
								if(filesystem::exists(fullPath, ec) && !ec)
									continue;
								ImageFileData data(fullPath, directoryPath);
								imageSet->Add(std::move(data));
								imageSet->SetRemoteUrl(fullPath, url);
								addedRemote = true;
								++remoteFrames;
							}
							if(addedRemote)
								++remoteSprites;
							cur.Consume(',');
						}
					}
					else
						cur.SkipValue();
					if(!cur.Consume(','))
						break;
				}
			}
			Logger::Log("Asset manifest loaded: " + to_string(localCount) + " local core files, "
				+ to_string(remoteSprites) + " remote sprites (" + to_string(remoteFrames) + " frames).",
				Logger::Level::INFO);
			continue;
		}
#endif

		vector<filesystem::path> imageFiles = Files::RecursiveList(directoryPath);
		for(auto &path : imageFiles)
			if(ImageSet::IsImage(path))
			{
				ImageFileData data(path, directoryPath);

				shared_ptr<ImageSet> &imageSet = images[data.name];
				if(!imageSet)
					imageSet.reset(new ImageSet(data.name));
				imageSet->Add(std::move(data));
			}
	}
	return images;
}



// Thread-safe way to draw the menu background.
void GameData::DrawMenuBackground(Panel *panel)
{
	objects.DrawMenuBackground(panel);
}

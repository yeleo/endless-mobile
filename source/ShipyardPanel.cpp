/* ShipyardPanel.cpp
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

#include "ShipyardPanel.h"

#include "text/Alignment.h"
#include "comparators/BySeriesAndIndex.h"
#include "ClickZone.h"
#include "DialogPanel.h"
#include "text/DisplayText.h"
#include "shader/FillShader.h"
#include "text/DisplayLabel.h"
#include "text/Font.h"
#include "text/FontSet.h"
#include "text/Format.h"
#include "GameData.h"
#include "Gamerules.h"
#include "Government.h"
#include "InputMode.h"
#include "LiveryPanel.h"
#include "Mission.h"
#include "Phrase.h"
#include "Planet.h"
#include "PlayerInfo.h"
#include "Point.h"
#include "Screen.h"
#include "ShareCodec.h"
#include "Ship.h"
#include "ShipNameDialogPanel.h"
#include "Swizzle.h"
#include "TacticalDrill.h"
#include "image/Sprite.h"
#include "image/SpriteSet.h"
#include "shader/SpriteShader.h"
#include "text/Truncate.h"
#include "UI.h"

#include <algorithm>
#include <utility>

class System;

using namespace std;

namespace {
	// Label for the description field of the detail pane.
	const string DESCRIPTION = "description";
}



ShipyardPanel::ShipyardPanel(PlayerInfo &player, const Sale<Ship> &stock)
	: ShopPanel(player, false), modifier(0), shipyard(stock), initialFleetUsage(player.FleetCost())
{
	static map<string, vector<string>> cachedCatalog;
	static size_t cachedShipCount = 0;
	if(cachedShipCount != GameData::Ships().size())
	{
		cachedCatalog.clear();
		for(const auto &it : GameData::Ships())
			cachedCatalog[it.second.Attributes().Category()].push_back(it.first);
		for(pair<const string, vector<string>> &it : cachedCatalog)
			sort(it.second.begin(), it.second.end(), BySeriesAndIndex<Ship>());
		cachedShipCount = GameData::Ships().size();
	}
	catalog = cachedCatalog;
}



void ShipyardPanel::Step()
{
	ShopPanel::Step();
	ShopPanel::CheckForMissions(Mission::SHIPYARD);
	ShopPanel::ValidateSelectedShips();
	if(!GetUI().IsTop(this) || DoHelp("shipyard") || hasDoneFleetCapacityWarning)
		return;

	int capacity = player.FleetCapacity();
	if(initialFleetUsage <= capacity && player.FleetCost() > capacity)
	{
		hasDoneFleetCapacityWarning = true;
		bool shipCap = GameData::GetGamerules().GetFleetSizeLimitation() == Gamerules::FleetSizeLimitation::SHIP_CAP;
		GetUI().Push(DialogPanel::Info("当前在役护航舰已超出舰队行政容量上限。"
			"须先在此封存或出售多余护航舰以腾出编制，方可获准离港"s +
			(shipCap ? "。" : "；亦可换乘一艘占编配额更高的旗舰——"
			"因为旗舰本身不计入舰队容量限制。")));
	}
}



int ShipyardPanel::TileSize() const
{
	return SHIP_SIZE;
}



bool ShipyardPanel::HasItem(const string &name) const
{
	const Ship *ship = GameData::Ships().Get(name);
	return shipyard.Has(ship);
}



void ShipyardPanel::DrawItem(const string &name, const Point &point)
{
	const Ship *ship = GameData::Ships().Get(name);
	zones.emplace_back(point, Point(SHIP_SIZE, SHIP_SIZE), ship);
	if(point.Y() + SHIP_SIZE / 2 < Screen::Top() || point.Y() - SHIP_SIZE / 2 > Screen::Bottom())
		return;

	DrawShip(*ship, point, ship == selectedShip);
}



double ShipyardPanel::ButtonPanelHeight() const
{
	// The 50 = (3 x 10 (pad) + 20 x 1 (text)) for the credit information line.
	// Add 20 to make room for the fleet capacity line if that gamerule is active.
	// Reserve one extra row for the free hangar livery dock button.
	return 50 + BUTTON_HEIGHT * 3 + BUTTON_ROW_PAD * 2 + 20 * hasFleetCapacity;
}



double ShipyardPanel::DrawDetails(const Point &center)
{
	string selectedItem = "未选定舰船";
	const Font &font = FontSet::Get(14);

	double heightOffset = 20.;

	if(selectedShip)
	{
		shipInfo.Update(*selectedShip, player, hasFleetCapacity, collapsed.contains(DESCRIPTION), true);
		selectedItem = CjkDisplay::ObjectLabel("ship", selectedShip->DisplayModelName());

		const Point spriteCenter(center.X(), center.Y() + 20 + TileSize() / 2);
		const Point startPoint(center.X() - INFOBAR_WIDTH / 2 + 20, center.Y() + 20 + TileSize());
		const Sprite *background = SpriteSet::Get("ui/shipyard selected");
		SpriteShader::Draw(background, spriteCenter);

		const Sprite *shipSprite = selectedShip->GetSprite();
		if(shipSprite)
		{
			const float spriteScale = min(1.f, (INFOBAR_WIDTH - 60.f) / max(shipSprite->Width(), shipSprite->Height()));
			const Swizzle *swizzle = selectedShip->CustomSwizzle()
				? selectedShip->CustomSwizzle() : GameData::PlayerGovernment()->GetSwizzle();
			DrawThumbnail(*selectedShip, true, spriteCenter, spriteScale, swizzle);
		}

		const bool hasDescription = shipInfo.DescriptionHeight();

		double descriptionOffset = hasDescription ? 40. : 0.;

		if(hasDescription)
		{
			if(!collapsed.contains(DESCRIPTION))
			{
				descriptionOffset = shipInfo.DescriptionHeight();
				shipInfo.DrawDescription(startPoint);
			}
			else
			{
				const Color &dim = *GameData::Colors().Get("medium");
				font.Draw(CjkDisplay::Label(DESCRIPTION), startPoint + Point(35., 12.), dim);
				const Sprite *collapsedArrow = SpriteSet::Get("ui/collapsed");
				SpriteShader::Draw(collapsedArrow, startPoint + Point(20., 20.));
			}

			// Calculate the ClickZone for the description and add it.
			const Point descriptionDimensions(INFOBAR_WIDTH, descriptionOffset);
			const Point descriptionCenter(center.X(), startPoint.Y() + descriptionOffset / 2);
			const ClickZone<string> collapseDescription = ClickZone<string>(
				descriptionCenter, descriptionDimensions, DESCRIPTION);
			categoryZones.emplace_back(collapseDescription);
		}

		const Point attributesPoint(startPoint.X(), startPoint.Y() + descriptionOffset);
		const Point outfitsPoint(startPoint.X(), attributesPoint.Y() + shipInfo.AttributesHeight());
		shipInfo.DrawAttributes(attributesPoint);
		shipInfo.DrawOutfits(outfitsPoint);

		heightOffset = outfitsPoint.Y() + shipInfo.OutfitsHeight();
	}

	// Draw this string representing the selected ship (if any), centered in the details side panel.
	const Color &bright = *GameData::Colors().Get("bright");
	const Point selectedPoint(center.X() - INFOBAR_WIDTH / 2, center.Y());
	font.Draw({selectedItem, {INFOBAR_WIDTH, Alignment::CENTER, Truncate::MIDDLE}},
		selectedPoint, bright);

	return heightOffset;
}



void ShipyardPanel::DrawButtons()
{
	// There will be two rows of buttons:
	//  [    Buy    ] [    Sell    ] [ Sell Hull ]
	//    Quantity [Dropdown]        [   Leave   ]
	const double safeBottom = Screen::SafeBottom();
	const double safeRight = Screen::SafeRight();
	const double sidebarRight = Screen::Right() - safeRight;
	const double rowOffsetY = BUTTON_HEIGHT + BUTTON_ROW_PAD;
	const double rowBaseY = Screen::BottomRight().Y() - safeBottom - rowOffsetY - .5 * BUTTON_HEIGHT - BUTTON_ROW_START_PAD;
	const double buttonOffsetX = BUTTON_WIDTH + BUTTON_COL_PAD;
	const double buttonCenterX = sidebarRight - SIDEBAR_WIDTH / 2 - 1.;
	const Point buttonSize{BUTTON_WIDTH, BUTTON_HEIGHT};

	// Draw the button panel (shop side panel footer, extending to physical right edge).
	const Point buttonPanelSize(SIDEBAR_WIDTH + safeRight, ButtonPanelHeight() + safeBottom);
	const Rectangle buttonsFooter(Screen::BottomRight() - .5 * buttonPanelSize, buttonPanelSize);
	FillShader::Fill(buttonsFooter, *GameData::Colors().Get("shop side panel background"));
	FillShader::Fill(
		Point(sidebarRight - SIDEBAR_WIDTH / 2 + safeRight / 2, Screen::Bottom() - safeBottom - ButtonPanelHeight()),
		Point(SIDEBAR_WIDTH + safeRight, 1), *GameData::Colors().Get("shop side panel footer"));

	// Set up font size and colors for the credits.
	const Font &font = FontSet::Get(14);
	const Color &bright = *GameData::Colors().Get("bright");
	const Color &dim = *GameData::Colors().Get("medium");

	// Draw the row for credits display.
	const Point creditsPoint(
		sidebarRight - SIDEBAR_WIDTH + 10,
		Screen::Bottom() - safeBottom - ButtonPanelHeight() + 10);
	font.Draw("持有信用：", creditsPoint, dim);
	const string credits = Format::CreditString(player.Accounts().Credits());
	font.Draw({credits, {SIDEBAR_WIDTH - 20, Alignment::RIGHT}}, creditsPoint, bright);

	// Draw the row for your fleet capacity.
	if(hasFleetCapacity)
	{
		const Point fleetCapPoint(
			sidebarRight - SIDEBAR_WIDTH + 10,
			Screen::Bottom() - safeBottom - ButtonPanelHeight() + 30);
		font.Draw("舰队容量：", fleetCapPoint, dim);
		string limit = Format::AbbreviatedNumber(player.FleetCost()) + " / "
			+ Format::AbbreviatedNumber(player.FleetCapacity());
		font.Draw({limit, {SIDEBAR_WIDTH - 20, Alignment::RIGHT}}, fleetCapPoint, bright);
	}

	// Clear the buttonZones, they will be populated again as buttons are drawn.
	buttonZones.clear();

	// Row 0 (hangar livery dock & memory-isolated tactical drill)
	const double row0TotalW = BUTTON_WIDTH * 3 + BUTTON_COL_PAD * 2;
	const double row0HalfW = (row0TotalW - BUTTON_COL_PAD) * 0.5;
	const string liveryLabel = (InputMode::Current() == InputMode::KEYBOARD_MOUSE) ? "涂装[V]" : "涂装";
	DrawButton(liveryLabel,
		Rectangle(Point(buttonCenterX - (row0HalfW + BUTTON_COL_PAD) * 0.5, rowBaseY + rowOffsetY * -1),
			Point(row0HalfW, BUTTON_HEIGHT)),
		!player.Ships().empty(), hoverButton == 'v', 'v');
	DrawButton("战术演习",
		Rectangle(Point(buttonCenterX + (row0HalfW + BUTTON_COL_PAD) * 0.5, rowBaseY + rowOffsetY * -1),
			Point(row0HalfW, BUTTON_HEIGHT)),
		!player.Ships().empty(), hoverButton == 't', 't');

	// Row 1
	DrawButton("购买",
		Rectangle(Point(buttonCenterX + buttonOffsetX * -1, rowBaseY + rowOffsetY * 0), buttonSize),
		static_cast<bool>(CanDoBuyButton()), hoverButton == 'b', 'b');
	DrawButton("出售",
		Rectangle(Point(buttonCenterX + buttonOffsetX * 0, rowBaseY + rowOffsetY * 0), buttonSize),
		static_cast<bool>(playerShips.size()), hoverButton == 's', 's');
	DrawButton("单售舰体",
		Rectangle(Point(buttonCenterX + buttonOffsetX * 1, rowBaseY + rowOffsetY * 0), buttonSize),
		static_cast<bool>(playerShips.size()), hoverButton == 'r', 'r');
	// Row 2
	DrawButton("离厂",
		Rectangle(Point(buttonCenterX + buttonOffsetX * 1, rowBaseY + rowOffsetY * 1), buttonSize),
		true, hoverButton == 'l', 'l');

	font.Draw("数量：", Point(sidebarRight, Screen::Bottom()) - Point(SIDEBAR_WIDTH - 10, 33 + safeBottom), dim);

	const Point sqCenter = Point(sidebarRight, Screen::Bottom()) - Point(135, 25 + safeBottom);
	selectedQuantity->SetPosition(Rectangle(sqCenter, {86, 20}));

	// Draw tooltips for the button being hovered over:
	string tooltip = GameData::Tooltip(string("shipyard: ") + hoverButton);
	if(!tooltip.empty())
	{
		buttonsTooltip.IncrementCount();
		if(buttonsTooltip.ShouldDraw())
		{
			buttonsTooltip.SetZone(buttonsFooter);
			buttonsTooltip.SetText(tooltip);
			buttonsTooltip.Draw();
		}
	}
	else
		buttonsTooltip.DecrementCount();

	// Draw the tooltip for your full number of credits.
	const Rectangle creditsBox = Rectangle::FromCorner(creditsPoint,
		Point(SIDEBAR_WIDTH - 20, 15 + 20 * hasFleetCapacity));
	if(creditsBox.Contains(hoverPoint))
	{
		creditsTooltip.IncrementCount();
		if(creditsTooltip.ShouldDraw())
		{
			creditsTooltip.SetZone(creditsBox);
			string tooltipText = Format::CreditString(player.Accounts().Credits(), false);
			if(hasFleetCapacity)
				tooltipText += '\n' + string("舰队规模已用 ") + Format::Number(player.FleetCost()) + " / "
					+ Format::Number(player.FleetCapacity());
			creditsTooltip.SetText(tooltipText);
			creditsTooltip.Draw();
		}
	}
	else
		creditsTooltip.DecrementCount();
}



ShopPanel::TransactionResult ShipyardPanel::HandleShortcuts(SDL_Keycode key)
{
	TransactionResult result = false;
	if(key == 'b')
	{
		// Buy up to <modifier> ships.
		result = CanDoBuyButton();
		if(result)
			DoBuyButton();
	}
	else if(key == 's')
	{
		// Sell selected ships and outfits.
		if(playerShip)
			Sell(false);
	}
	else if(key == 'v' && !player.Ships().empty())
	{
		shared_ptr<Ship> target = player.FlagshipPtr();
		if(playerShip)
			for(const auto &s : player.Ships())
				if(s.get() == playerShip)
				{
					target = s;
					break;
				}
		if(!target && !player.Ships().empty())
			target = player.Ships().front();
		GetUI().Push(new LiveryPanel(player, target));
	}
	else if(key == 't' && !player.Ships().empty())
	{
		shared_ptr<Ship> target = player.FlagshipPtr();
		if(playerShip)
			for(const auto &s : player.Ships())
				if(s.get() == playerShip)
				{
					target = s;
					break;
				}
		if(!target && !player.Ships().empty())
			target = player.Ships().front();
		SharePayload p;
		p.mode = "trial";
		p.shipName = target ? target->TrueModelName() : "Sparrow";
		if(target && target->CustomSwizzle())
		{
			const string &tn = target->CustomSwizzle()->TrueName();
			try { p.swizzle = max(0, min(28, stoi(tn))); } catch(...) { p.swizzle = 0; }
		}
		p.seed = static_cast<uint32_t>(day * 2654435761u + 0x12345u);
		if(player.IsLoaded())
			p.captainName = CjkDisplay::FormatPilotName(player.FirstName(), player.LastName());
		p.giftId = ShareCodec::GenerateGiftId(p.seed);
		GetUI().Push(new TacticalDrillPanel(player, GetUI(), p, target, false));
	}
	else if(key == 'r' || key == 'u')
	{
		// Sell selected ships and move outfits to Storage.
		if(playerShip)
			Sell(true);
	}

	return result;
}



ShopPanel::TransactionResult ShipyardPanel::CanDoBuyButton() const
{
	if(!selectedShip)
		return false;

	int64_t cost = player.StockDepreciation().Value(*selectedShip, day);

	// Check that the player has any necessary licenses.
	int64_t licenseCost = LicenseCost(&selectedShip->Attributes());
	if(licenseCost < 0)
		return "建造或购置该型舰船须持有特种航行许可。"
			"你可能须完成特定委托任务方能取得该许可。";

	// Check if the player can't pay.
	cost += licenseCost;
	if(player.Accounts().Credits() < cost)
	{
		// Check if ships could be sold to pay for the new ship.
		for(const auto &it : player.Ships())
			cost -= player.FleetDepreciation().Value(*it, day);

		if(player.Accounts().Credits() >= cost)
		{
			string ship = (player.Ships().size() == 1) ? "当前座舰" : "部分现有舰船";
			return "你持有的信用点不足以购置该舰。"
				"若意欲购置，须先出售" + ship + "。";
		}

		// Check if the license cost is the tipping point.
		if(player.Accounts().Credits() >= cost - licenseCost)
			return "你持有的信用点不足以购置该舰——"
				"办理配套航行许可还需额外支付 " + Format::AbbreviatedNumber(licenseCost) +
				" 信用点。"
				"不妨前往星际银行核查是否可申请授信贷款。";

		return "你持有的信用点不足以购置该舰。"
				"不妨前往星际银行核查是否可申请授信贷款。";
	}
	return true;
}



void ShipyardPanel::DoBuyButton()
{
	int64_t licenseCost = LicenseCost(&selectedShip->Attributes());
	if(licenseCost < 0)
		return;

	const string &quantity = selectedQuantity->Text();
	modifier = quantity.empty() ? 1 : stoi(quantity);
	string message;
	if(licenseCost)
		message = "提示：除舰船售价外，还需另付 " + Format::CreditString(licenseCost)
			+ " 用于申办该舰运营许可（不含船体购置费）。"
			" 若无异议，请为这艘新造的 ";
	else
		message = "请为新购入的 ";

	if(modifier == 1)
		message += CjkDisplay::ObjectLabel("ship", selectedShip->DisplayModelName()) + " 命名！（留空则由星港自动指派舷号舰名。）";
	else
		message += CjkDisplay::ObjectLabel("ship", selectedShip->DisplayModelName(), selectedShip->PluralModelName()) + " 批量命名！（留空则自动生成舰名。）";

	GetUI().Push(ShipNameDialogPanel::Create(
			DialogPanel::FunctionButton(this, "购入", 'b', &ShipyardPanel::BuyShip),
			message));
}



void ShipyardPanel::Sell(bool storeOutfits)
{
	static const int MAX_LIST = 20;

	int count = playerShips.size();
	int initialCount = count;
	string message;

	if(storeOutfits && !planet->HasOutfitter())
	{
		message = "警示：该行星未设整备库，"
			"无法将拆下的舰装留在仓储中保全。\n";
		storeOutfits = false;
	}
	// Never allow keeping outfits where they cannot be retrieved.
	// TODO: Consider how to keep outfits in Cargo in the future.

	if(!storeOutfits)
		message += "确认售出 ";
	else if(count == 1)
		message = "确认剥离并售出舰体：";
	else
		message = "确认剥离并售出以下舰体：";
	if(count == 1)
		message += playerShip->GivenName();
	else if(count <= MAX_LIST)
	{
		auto it = playerShips.begin();
		message += (*it++)->GivenName();
		--count;

		if(count == 1)
			message += " 与 ";
		else
		{
			while(count-- > 1)
				message += ",\n" + (*it++)->GivenName();
			message += "，\n以及 ";
		}
		message += (*it)->GivenName();
	}
	else
	{
		auto it = playerShips.begin();
		message += (*it++)->GivenName() + ",\n";
		for(int i = 1; i < MAX_LIST - 1; ++i)
			message += (*it++)->GivenName() + ",\n";

		message += "以及另外 " + to_string(count - (MAX_LIST - 1)) + " 艘舰船";
	}
	// To allow calculating the sale price of all the ships in the list,
	// temporarily copy into a shared_ptr vector:
	vector<shared_ptr<Ship>> toSell;
	for(const auto &it : playerShips)
		toSell.push_back(it->shared_from_this());
	int64_t total = player.FleetDepreciation().Value(toSell, day, storeOutfits);

	message += ((initialCount > 2) ? "\n回收总价 " : "，回收总价 ") + Format::CreditString(total) + "？";

	if(storeOutfits)
	{
		message += " 舰上原有装备将转入本港仓储封存。";
		GetUI().Push(DialogPanel::CallFunctionIfOk(this, &ShipyardPanel::SellShipChassis, message, Truncate::MIDDLE));
	}
	else
		GetUI().Push(DialogPanel::CallFunctionIfOk(this, &ShipyardPanel::SellShipAndOutfits, message, Truncate::MIDDLE));
}



bool ShipyardPanel::BuyShip(const string &name)
{
	int64_t licenseCost = LicenseCost(&selectedShip->Attributes());
	if(licenseCost)
	{
		player.Accounts().AddCredits(-licenseCost);
		for(const string &licenseName : selectedShip->Attributes().Licenses())
			if(!player.HasLicense(licenseName))
				player.AddLicense(licenseName);
	}

	for(int i = 1; i <= modifier; ++i)
	{
		// If no name is given, choose a random name. Otherwise, if buying
		// multiple ships, append a number to the given ship name.
		string shipName = name;
		if(name.empty())
			shipName = GameData::Phrases().Get("civilian")->Get();
		else if(modifier > 1)
			shipName += " " + to_string(i);

		if(!player.BuyShip(selectedShip, shipName))
			break;
	}

	playerShip = &*player.Ships().back();
	playerShips.clear();
	playerShips.insert(playerShip);
	CheckSelection();

	// Close the dialog.
	return true;
}



void ShipyardPanel::SellShipAndOutfits()
{
	SellShip(false);
}



void ShipyardPanel::SellShipChassis()
{
	SellShip(true);
}



void ShipyardPanel::SellShip(bool storeOutfits)
{
	for(Ship *ship : playerShips)
		player.SellShip(ship, storeOutfits);
	playerShips.clear();
	playerShip = nullptr;
	for(const shared_ptr<Ship> &ship : player.Ships())
		if(ship->GetSystem() == player.GetSystem() && !ship->IsDisabled())
		{
			playerShip = ship.get();
			break;
		}
	if(playerShip)
		playerShips.insert(playerShip);
}



int ShipyardPanel::FindItem(const string &text) const
{
	int bestIndex = 9999;
	int bestItem = -1;
	auto it = zones.begin();
	for(unsigned int i = 0; i < zones.size(); ++i, ++it)
	{
		const Ship *ship = it->GetShip();
		int index = CjkDisplay::SearchObject("ship", ship->DisplayModelName(), text);
		if(index >= 0 && index < bestIndex)
		{
			bestIndex = index;
			bestItem = i;
			if(!index)
				return i;
		}
	}
	return bestItem;
}

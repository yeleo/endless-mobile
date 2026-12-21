/* CloudSyncPanel.h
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

#pragma once

#include "Panel.h"
#include "Rectangle.h"

#include <array>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

class PlayerInfo;



// Quantum Black Box (量子黑匣子) cross-platform cloud save UI backed by
// Tencent Cloud COS 60s Presigned URLs (or ?mock_cloud=1 in local QA).
class CloudSyncPanel : public Panel {
public:
	struct CloudAuth {
		bool loggedIn = false;
		std::string provider = "guest";
		std::string username;
		std::string uid;
		bool hasBoundAccount = false;
	};

	struct CloudSlot {
		int slotIndex = 0;
		bool unlocked = false;
		std::string pilotName;
		std::string flagship;
		std::string system;
		int64_t credits = 0;
		double playTime = 0.;
		std::string updatedAt;
		int64_t sizeBytes = 0;
		std::string fileName;
	};

	static bool IsCloudAvailable();

	CloudSyncPanel(PlayerInfo &player, std::string localFilePath = "",
		std::function<void()> onCloudRestored = nullptr);

	virtual void Draw() override;


protected:
	virtual bool KeyDown(SDL_Keycode key, Uint16 mod, const Command &command, bool isNewPress) override;
	virtual bool Click(int x, int y, MouseButton button, int clicks) override;


private:
	struct HitZone {
		Rectangle rect;
		int action = 0;
		int slotIndex = -1;
	};

	struct LocalSummary {
		bool exists = false;
		std::string fileName;
		std::string pilotName;
		std::string flagship;
		std::string system;
		int64_t credits = 0;
		double playTime = 0.;
		std::string updatedAt;
		std::string rawText;
	};

	void RefreshCloudState();
	void RefreshLocalSummary();
	void PromptAuth(const std::string &mode);
	void OnAuthUsername(const std::string &username);
	void OnAuthPassword(const std::string &password);
	void SubmitAuth(const std::string &mode, const std::string &username, const std::string &password);
	void RequestUnlockSlot(int slotIndex);
	void HandleUploadClick(int slotIndex);
	void HandleDownloadClick(int slotIndex);
	void ExecuteUpload(int slotIndex);
	void ExecuteDownload(int slotIndex);
	void ParseSlotsJson(const std::string &json);

private:
	PlayerInfo &player;
	std::string localFilePath;
	std::function<void()> onCloudRestored;

	CloudAuth auth;
	std::array<CloudSlot, 3> slots;
	LocalSummary localSummary;
	int selectedSlot = 0;
	std::string statusMessage;
	std::string pendingAuthMode;
	std::string pendingAuthUser;
	bool busy = false;

	// Conflict comparison modal state.
	bool conflictOpen = false;
	int conflictSlot = -1;
	bool conflictFromUpload = false;

	std::vector<HitZone> zones;
};

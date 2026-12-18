# 《沧茫星穹》（Endless Sky 移动端与中文本地化衍生版）

本作是经典开源太空探索、贸易与舰队战斗游戏 **Endless Sky** 的移动端适配与中文本地化衍生版本，面向 Android 触控设备与 WebGL2 / 小游戏（WASM）平台进行全面界面精简、FreeType 动态字形图集渲染及硬科幻风格汉化。

## 上游来源与致谢

- **游戏本体上游**：[endless-sky/endless-sky](https://github.com/endless-sky/endless-sky)（Michael Zahniser 及社区贡献者）
- **Android 移植上游**：[thewierdnut/endless-mobile](https://github.com/thewierdnut/endless-mobile)
- **中文社区参考**：[SoluteToNight/endless-sky-CN](https://github.com/SoluteToNight/endless-sky-CN)

## 开源协议与版权声明

- **程序代码与数据脚本**：遵循 **GNU General Public License v3.0 or later (GPL-3.0+)**，完整许可文本见根目录 [license.txt](license.txt)。
- **美术与音效资源**：遵循 **CC-BY-SA-4.0** 及公有领域授权，逐项署名清单见根目录 [copyright](copyright) 与 [credits.txt](credits.txt)。
- **内置扩展模块**：
  - `compact_layout`：移动端窄屏紧凑界面布局（GPL-3.0+）
  - `too.many.asteroids`：精简装饰性小行星以提升移动端帧率（Copyright (c) 2026 zuckung，**MIT License**）
  - `no.more.mereti.mines`：优化梅雷蒂团战弹幕性能（Copyright (c) 2024 zuckung，**MIT License**）

## 构建说明

### Desktop（CMake）
使用 CMake 构建桌面端可执行文件，具体依赖见 [docs/readme-developer.md](docs/readme-developer.md)。

### Android（NDK + Gradle）
1. 运行资产打包脚本生成本地化数据覆写与内置扩展：
   ```bash
   python android/app/prepare_assets.py --platform android
   ```
2. 构建前注入 C++ 硬编码中文映射（CI 自动执行，构建后还原）：
   ```bash
   python scripts/inject_hardcoded.py
   ```
3. 使用 Gradle 编译 `android/` 工程。

### Web / 小游戏（WASM / WebGL2）
WASM 构建配置与 CDN 分包工具位于 `web/` 与 `tools/web/`。

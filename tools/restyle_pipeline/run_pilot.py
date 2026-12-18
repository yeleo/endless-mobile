#!/usr/bin/env python3
"""Stage 0 Pilot Review Pack generator using offline style_rag (read-only on localization/).

Extracts L3 narrative, L2 lore (planets + ships), and Phrase anti-archaic samples
from data/ and localization/zh_data/, queries state/style_rag_index/ for 2 matching
Liu Cixin excerpts per item, expands phrases 5 times, and writes ../state/pilot_review_pack.md.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"
ZH_DATA_DIR = REPO_ROOT / "localization" / "zh_data"
DEFAULT_OUT = REPO_ROOT.parent / "state" / "pilot_review_pack.md"

STYLE_RAG_DIR = Path(__file__).resolve().parent / "style_rag"
if str(STYLE_RAG_DIR) not in sys.path:
    sys.path.insert(0, str(STYLE_RAG_DIR))

from query import StyleRagSearcher  # noqa: E402


# ---------------------------------------------------------------------------
# Candidate Liu Cixin-style rewrites (80% calm plain description + 20% scale
# contrast; zero pseudo-archaic prose, zero adjective stacking, zero 3-body memes)
# ---------------------------------------------------------------------------

CANDIDATE_TEXTS: dict[str, str] = {
    "Pact Recon 0": """停在<ship>旁边的那艘货船状况很差。船体外壳布满了爆能武器留下的烧蚀坑，还有几处较大的凹陷，看起来像是导弹命中的痕迹。几名船员和穿民兵制服的人正在往船壳上焊接新装甲板，货船船长则在一旁跟一名年轻的女民兵军官激烈地交谈着。
[choice]
	（走过去看看发生了什么。）
	（别管闲事，走开。）
[decline]
	你听了几句，大致明白了情况：这艘货船遭到了海盗袭击，当地民兵正在帮他们抢修。“补好漆就跟新的一样。”女军官说。但货船船长显然不这么看，他没再多说，转身走回船上和船员一起干活。
	女军官回头看了一眼，发现你在旁听，便朝你挥了挥手。“不用拘束，”她说，“看样子，你不是本地人吧？”
[choice]
	“你怎么看出来的？”
	“这一带的海盗很猖獗吗？”
[goto pirates]
	“因为本地船长早就见怪不怪了。头一次见到十来艘被打烂的船，你还会多看两眼，看久了也就麻木了，各走各的路。”
	“这一带的海盗很猖獗吗？”你问。
[label pirates]
	“比你常跑的北方星域要严重得多。海军平时根本不来这一带巡逻，除非上面盯上了某个大头目。正因为这样，海盗在南边几乎毫无顾忌。”她停顿了一下，回头看了眼那艘货船，神情有些担忧，“而且海盗的舰队一年比一年大。”
[choice]
	“有什么我能帮上忙的吗？”
	“我很想帮忙，但我的船不是战舰。”
[goto warship]
	“还真有。”她说，“听说过‘南部共同防御公约’吗？”
[goto pact]
[label warship]
	“不一定要直接上战场。”她说，“听说过‘南部共同防御公约’吗？”
[label pact]
[choice]
	“没有，那是什么？”
	“听说过。”
[goto eyes]
	她说：“我们是一些决定联合起来的行星。既然海军不再巡逻这片星域，遏制海盗就只能靠我们自己。如果海盗真想干票大的，比如占领整颗行星，受袭的星球就可以向整个公约求援。平时，我们也会像你刚才看到的这样，尽可能帮一把过往商船。”
	“听起来是个好主意。”你说。
[label eyes]
	“公约最近启动了一项新计划，由我负责，”她说，“叫‘千眼计划’。我们希望商船船长能共享各自飞船的扫描仪日志，用商船航线组成一张监控网络。你不用去跟海盗交火，只要在航行中记下他们的动向就行。有兴趣吗？”
[choice]
	“没问题，我很乐意帮忙。”
	“抱歉，听起来风险太大了。”
[decline]
	“太好了！”她说，“眼下我们需要人手去看看南部边缘那几个星系的情况。你只需飞过那些星系，然后去<destination>的基地提交记录。我把目标星系标在你的星图上。对了，我叫芙蕾雅·温特斯。”
	“<first> <last>。”你报上名字，和她握了握手。
	“很高兴认识你，<last>船长。多一双眼睛总是好事。我在<origin>的事情办完后也会去<planet>，到时候见。”
[accept]""",
    "Pact Recon 1": """[on offer dialog]
你收到了一条来自芙蕾雅的信息，她是负责追踪海盗动向的民兵军官。“你好，<last>船长。希望你还有兴趣继续参与我们的‘千眼计划’。我们需要尘埃带中部那几个无人星系的更多情报，”她说，“因为这几个星系比较偏远，报酬会比上次高一些。和上次一样，跑完后去<destination>交差就行。”
[on complete dialog]
你将传感器日志传输给了芙蕾雅。她对你的工作表示感谢，并支付了<payment>。“等我们下次还需要人手时，我会再联系你。”她说。""",
    "Earth": """人类文明的摇篮，地球的人口仍是其他任何定居行星的两倍以上。连绵的城市覆盖了大片陆地，许多城区拥挤而危险。一些人拼命攒钱，只为买一张离开地球的船票；而另一些出生在遥远星域的人，却会专程远航回来，像朝圣一样看一眼这颗曾经承载了全人类历史的星球。
人类文明的摇篮，也是你的出生地。地球的人口仍是其他任何定居行星的两倍以上。连绵的城市覆盖了大片陆地，许多城区拥挤而危险。一些人拼命攒钱，只为逃离这里；而另一些出生在遥远星域的人，却会专程远航回来，像朝圣一样看一眼这颗曾经承载了全人类历史的星球。
	地球同时也是共和国的首都。当一颗行星的人口比其他一百颗行星加起来还要多时，代议制就会变得非常棘手。最终，较小的定居点只能被合并成一个个联合选区，共同推举一名代表——这也是边疆世界长期不满的根源。""",
    "Mars": """火星是人类第一次行星地球化的尝试。尽管地表至今仍是干燥寒冷的荒漠，但大气已经可以不戴氧气面罩直接呼吸，部分地区也能生长相当数量的植物。
	只要攒够了星际旅行的路费，人们自然会选择宜居得多的外星世界。因此，火星上的农场和牧场大多由无力负担高昂船票的地球贫困家庭经营，还有些年轻人来这里打工，只是为了攒出人生中唯一一次踏上其他星球的路费。""",
    "New Boston": """新波士顿是一颗毫无特别之处的行星。大部分陆地都是潮湿的沼泽，沿海地区经常发生洪涝。这颗星球的经济主要依靠农业：一部分农场生产粮食运往地球等地，但更多的耕地用来种植纤维作物，收割后直接送进太空港城市的纺织厂加工。
新波士顿是一颗毫无特别之处的行星……当然，对你来说唯一的特别之处，是它恰好是你的故乡。
	这里大部分土地都是潮湿的沼泽，沿海地区常年受洪水侵扰。除了少量粮食作物，大多数农场主都改种适合湿地的亚麻和黄麻，用来织造亚麻布和粗麻袋。城里的纺织厂闷热且通风不良，但收入比种地更高，也更稳定。""",
    "Clink": """大约十年前，楚格星的一家矿业公司在这颗卫星上建起了殖民点。由于长期遭受小行星频繁撞击，这里的地壳富含稀有金属。这里的大气稀薄到必须佩戴呼吸器才能生存，而微弱的重力又让采矿扬起的粉尘常年悬浮在空中，久久不散。
	留在这里的矿工关系十分紧密，他们大多是十年前第一批登陆开拓的原班人马。对外来者，他们向来不怎么热情；这里的港口设施也简陋到极点，甚至不给过往船只储备燃料。""",
    "Foundry": """铸造星是辛迪加船业的总部所在，人类星域超过一半的商用货船都在这里建造。尽管工业烟雾笼罩了星球的大片区域，这里依然保留着大片未受破坏的森林和巍峨的山脉。
	辛迪加在铸造星实行了相当优厚的休假制度，允许工人每年休假长达一个月。许多人会趁着假期离开工厂和城市，走进荒野。船厂方面认为，这里造出的飞船之所以可靠性极高，很大程度上正归功于这项制度——精力充沛、心态放松的工人，远不容易犯下在太空中足以致命的装配失误。""",
    "Bactrian": """狮心“双峰驼”是大殖民时代留下的最后一种移动“城市巨舰”。在早期的深空拓荒年代，一艘远航船必须本身就是一个自给自足的小世界，哪怕连续数周见不到任何有人居住的行星也能维持运转。它既是货船，又是航母，同时在近距和远距交战中都具备相当强的火力。
	这种全能性自然也带来了高昂的造价。通常情况下，双峰驼只出售给经过深空地方政府背景审查的公民。""",
    "Leviathan": """参宿四船厂的“利维坦”早在共和国成立之前就已经服役。虽然今天常被看作一款略显过时且笨重的老型号，它在战场上依然是一股不可小觑的力量。""",
    "Falcon": """南河三“猎鹰”是平民能合法买到的最强主力战舰之一，外形比古老而略显笨重的利维坦更加修长，机动性也更胜一筹。""",
    "Dreadnought": """“无畏舰”是南方船厂专为自由世界舰队设计的新型主力战舰，旨在提供一款能够正面对抗海军巡洋舰甚至航母的大型作战舰艇。""",
    "Carrier": """“航母”早已超出了普通战舰的范畴，它几乎就是一座能够机动的太空站：内部机库足以容纳整整一个中队的无人机和战机，舰员人数也够填满一座小型聚落。在交战中，它通常停留在阵线后方，放出舰载机和无人机直接接敌，同时用远程武器提供火力掩护。""",
}

# Candidate phrase definitions for 5x random expansion testing
CANDIDATE_PHRASE_DEFS: dict[str, list[dict[str, Any]]] = {
    "hostile militia": [
        {
            "weight": 1,
            "lines": [
                "\tword",
                '\t\t"趁我们还没打穿你的驾驶舱，赶紧滚吧，海盗！"',
                '\t\t"我们的存在，就是为了清理你们这种渣滓。"',
                '\t\t"我们升空作战，就是为了保护家人不受你们这种人的威胁！"',
                '\t\t"立即退出这个星系，否则我们就把你的船拆成废铁！"',
                '\t\t"别指望从我们这儿抢到一吨货，准备接火吧！"',
            ],
        }
    ],
    "hostile syndicate": [
        {
            "weight": 1,
            "lines": [
                "\tword",
                '\t\t"依据辛迪加实业公司章程第8章第22条赋予我的权限……准备受死吧！"',
                '\t\t"自由贸易的敌人，就是辛迪加实业的敌人。"',
                '\t\t"我们的职责就是保护辛迪加的雇员，不受你们这种暴徒的滋扰！"',
                '\t\t"你正在干扰辛迪加的正常航运秩序，本舰队已授权将你就地击毁。"',
                '\t\t"攻击辛迪加的资产是最愚蠢的决定，准备承担后果吧。"',
            ],
        }
    ],
    "navy protection hail": [
        {
            "weight": 1,
            "lines": [
                "\tword",
                '\t\t"共和国海军巡逻舰队正在维护周边航道安全，请保持通讯频道畅通。"',
                '\t\t"这片星域受共和国海军保护，海盗势力不敢轻易越界。"',
                '\t\t"海军舰队正在外环星区执行常态化巡航，确保商路畅通。"',
                '\t\t"我们正在核心星区执行警戒任务，保障所有合法公民的航行安全。"',
                '\t\t"共和国海军驻守于此，任何海盗袭扰都将遭到即时反击。"',
            ],
        }
    ],
    "rnas travel advisory": [
        {
            "weight": 1,
            "lines": [
                "\tword",
                '\t\t"请注意：自由星域的航行安全预警目前仍然有效。"',
                '\t\t"航行警告：海盗湾星域存在高强度非法武装活动，建议商船绕行。"',
                '\t\t"共和国海军强烈建议民用船只近期不要前往绿岩星。"',
                '\t\t"航行通告：天顶港周边海盗拦截频率上升，请谨慎规划跃迁路线。"',
                '\t\t"安全提示：风暴堡垒空域缺乏常规护航力量，过往船只请自行评估风险。"',
            ],
        }
    ],
    "kaatrij friendly hail": [
        {
            "weight": 1,
            "lines": [
                "\tword",
                '\t\t"敏锐的双眼，坦荡的同盟：愿我们共同的繁荣长存。"',
                '\t\t"欢迎降落行星港口，近距离参观一艘真正的奥尔克拉战舰。"',
                '\t\t"我们是新门阀的护盾，这一事实清晰明白，无需多言。"',
                '\t\t"致礼，远道而来的船长。愿你在我方星域的航行平稳顺利。"',
                '\t\t"保持审慎，保持诚实，这是卡特里吉氏族对每一位访客的期待。"',
            ],
        }
    ],
}


def extract_top_blocks(path: Path, prefix: str, target_names: list[str] | None = None) -> dict[str, list[str]]:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    blocks: dict[str, list[str]] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith(prefix):
            rest = line[len(prefix):].strip()
            if rest.startswith('"'):
                end = rest.find('"', 1)
                name = rest[1:end] if end != -1 else rest[1:]
            else:
                name = rest.split()[0] if rest else ""
            if target_names is None or name in target_names:
                block = [line]
                i += 1
                while i < len(lines) and (not lines[i] or lines[i][0] in (" ", "\t") or lines[i].startswith("#")):
                    block.append(lines[i])
                    i += 1
                while block and not block[-1].strip():
                    block.pop()
                blocks.setdefault(name, []).extend(block + [""])
                continue
        i += 1
    return blocks


def parse_phrase_blocks(path: Path) -> dict[str, list[dict[str, Any]]]:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    phrases: dict[str, list[dict[str, Any]]] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("phrase "):
            rest = line[7:].strip()
            if rest.startswith('"'):
                end = rest.find('"', 1)
                name = rest[1:end] if end != -1 else rest[1:]
                tail = rest[end + 1:].strip() if end != -1 else ""
            else:
                parts = rest.split()
                name = parts[0]
                tail = " ".join(parts[1:])
            weight = int(tail) if tail.isdigit() else 1
            block_lines: list[str] = []
            i += 1
            while i < len(lines) and (not lines[i] or lines[i][0] in (" ", "\t") or lines[i].startswith("#")):
                if lines[i].strip() and not lines[i].lstrip().startswith("#"):
                    block_lines.append(lines[i])
                i += 1
            phrases.setdefault(name, []).append({"weight": weight, "lines": block_lines})
            continue
        i += 1
    return phrases


def _strip_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "`" and s[-1] == "`")):
        return s[1:-1]
    return s


def expand_phrase(name: str, db: dict[str, list[dict[str, Any]]], rng: random.Random, depth: int = 0) -> str:
    if depth > 10 or name not in db:
        return f"[{name}]"
    variants = db[name]
    weights = [v["weight"] for v in variants]
    chosen = rng.choices(variants, weights=weights, k=1)[0]

    out_parts: list[str] = []
    lines = chosen["lines"]
    idx = 0
    while idx < len(lines):
        ln = lines[idx]
        indent = len(ln) - len(ln.lstrip("\t"))
        stripped = ln.strip()
        if indent == 1 and stripped in ("word", "phrase"):
            kind = stripped
            idx += 1
            opts: list[str] = []
            while idx < len(lines) and (len(lines[idx]) - len(lines[idx].lstrip("\t"))) >= 2:
                opts.append(_strip_quotes(lines[idx].strip()))
                idx += 1
            if opts:
                pick = rng.choice(opts)
                if kind == "phrase":
                    out_parts.append(expand_phrase(pick, db, rng, depth + 1))
                else:
                    pick = re.sub(
                        r"\$\{([^}]+)\}",
                        lambda m: expand_phrase(m.group(1), db, rng, depth + 1),
                        pick,
                    )
                    out_parts.append(pick)
            continue
        idx += 1
    return "".join(out_parts)


def extract_description(block: list[str]) -> str:
    return "\n".join(_strip_quotes(ln.strip()[12:]) for ln in block if ln.strip().startswith("description "))


def extract_mission_text(block: list[str]) -> str:
    parts: list[str] = []
    in_conv = False
    for ln in block:
        s = ln.strip()
        if s == "conversation":
            in_conv = True
            continue
        if in_conv:
            if s.startswith(("`", '"')):
                parts.append(_strip_quotes(s))
            elif s in ("choice", "decline", "accept") or s.startswith(("goto ", "label ")):
                parts.append(f"[{s}]")
        elif s.startswith("dialog "):
            parts.append(f"[dialog]\n{_strip_quotes(s[7:])}")
    return "\n".join(parts)


def query_rag(searcher: StyleRagSearcher, query: str, tag: str | None) -> list[dict[str, Any]]:
    hits = searcher.search(query, tag=tag, top_k=2)
    if len(hits) < 2:
        hits = searcher.search(query, tag=None, top_k=2)
    return hits


def format_rag_md(hits: list[dict[str, Any]]) -> str:
    out: list[str] = []
    for i, h in enumerate(hits, 1):
        snippet = h["text"].replace("\n", " ").strip()
        if len(snippet) > 180:
            snippet = snippet[:180] + "…"
        tags = ", ".join(h["tags"])
        out.append(f"  - **召回 {i}**（`{h['source']}` | 标签：`{tags}` | 相关度：`{h['score']}`）：{snippet}")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Stage 0 Pilot Review Pack (read-only on localization/)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output markdown path")
    args = parser.parse_args()

    searcher = StyleRagSearcher()
    rng = random.Random(20261218)

    fw_en = extract_top_blocks(DATA_DIR / "human" / "free worlds 0 prologue.txt", "mission ", ["Pact Recon 0", "Pact Recon 1"])
    fw_zh = extract_top_blocks(ZH_DATA_DIR / "human" / "free worlds 0 prologue.txt", "mission ", ["Pact Recon 0", "Pact Recon 1"])

    planet_names = ["Earth", "Mars", "New Boston", "Clink", "Foundry"]
    pl_en = extract_top_blocks(DATA_DIR / "map planets.txt", "planet ", planet_names)
    pl_zh = extract_top_blocks(ZH_DATA_DIR / "map planets.txt", "planet ", planet_names)

    ship_names = ["Bactrian", "Leviathan", "Falcon", "Dreadnought", "Carrier"]
    sh_en = extract_top_blocks(DATA_DIR / "human" / "ships.txt", "ship ", ship_names)
    sh_zh = extract_top_blocks(ZH_DATA_DIR / "human" / "ships.txt", "ship ", ship_names)

    hails_en_db = parse_phrase_blocks(DATA_DIR / "human" / "hails.txt")
    hails_zh_db = parse_phrase_blocks(ZH_DATA_DIR / "human" / "hails.txt")
    news_en_db = parse_phrase_blocks(DATA_DIR / "human" / "news.txt")
    news_zh_db = parse_phrase_blocks(ZH_DATA_DIR / "human" / "news.txt")
    succ_en_db = parse_phrase_blocks(DATA_DIR / "successors" / "successor hails.txt")
    succ_zh_db = parse_phrase_blocks(ZH_DATA_DIR / "successors" / "successor hails.txt")

    sections: list[str] = [
        "# Stage 0《大刘文风对比验收包》（Pilot Review Pack）",
        "",
        "> **说明**：本验收包由 `tools/restyle_pipeline/run_pilot.py` 调用离线 `style_rag`（`state/style_rag_index/`）自动生成，**只读不修改 `localization/zh_data/`**。",
        "> **重写准则**：80% 冷静平实白描 + 20% 精准尺度反差；严禁伪古风（“吾等”“汝”“贼氛”“流寇”）、严禁堆砌形容词、严禁玩三体梗。",
        "",
        "---",
        "",
        "## 一、L3 叙事样板（`data/human/free worlds 0 prologue.txt` 前 2 个主线任务）",
        "",
    ]

    for m in ["Pact Recon 0", "Pact Recon 1"]:
        en_t = extract_mission_text(fw_en[m])
        zh_t = extract_mission_text(fw_zh[m])
        hits = query_rag(searcher, zh_t[:140], "pragmatic_dialogue")
        sections.extend([
            f"### {m}",
            "**英文原文：**",
            "```text",
            en_t,
            "```",
            "**当前旧译：**",
            "```text",
            zh_t,
            "```",
            "**`style_rag` 召回参考：**",
            format_rag_md(hits),
            "",
            "**候选新译：**",
            "```text",
            CANDIDATE_TEXTS[m],
            "```",
            "",
        ])

    sections.extend([
        "---",
        "",
        "## 二、L2 百科样板（5 颗人类核心行星 + 5 艘主力舰船）",
        "",
    ])

    for p in planet_names:
        en_t = extract_description(pl_en[p])
        zh_t = extract_description(pl_zh[p])
        hits = query_rag(searcher, zh_t[:140], "social_chronicle")
        sections.extend([
            f"### 行星：{p}",
            "**英文原文：**",
            f"> {en_t.replace(chr(10), chr(10) + '> ')}",
            "",
            "**当前旧译：**",
            f"> {zh_t.replace(chr(10), chr(10) + '> ')}",
            "",
            "**`style_rag` 召回参考：**",
            format_rag_md(hits),
            "",
            "**候选新译：**",
            f"> {CANDIDATE_TEXTS[p].replace(chr(10), chr(10) + '> ')}",
            "",
        ])

    for s in ship_names:
        en_t = extract_description(sh_en[s])
        zh_t = extract_description(sh_zh[s])
        hits = query_rag(searcher, zh_t[:140], "engineering_crisis")
        sections.extend([
            f"### 舰船：{s}",
            "**英文原文：**",
            f"> {en_t.replace(chr(10), chr(10) + '> ')}",
            "",
            "**当前旧译：**",
            f"> {zh_t.replace(chr(10), chr(10) + '> ')}",
            "",
            "**`style_rag` 召回参考：**",
            format_rag_md(hits),
            "",
            "**候选新译：**",
            f"> {CANDIDATE_TEXTS[s].replace(chr(10), chr(10) + '> ')}",
            "",
        ])

    sections.extend([
        "---",
        "",
        "## 三、Phrase 去伪古风重灾区样板（附 5 次随机展开实测）",
        "",
    ])

    phrase_specs = [
        ("human/hails.txt", "hostile militia", hails_en_db, hails_zh_db, "pragmatic_dialogue"),
        ("human/hails.txt", "hostile syndicate", hails_en_db, hails_zh_db, "pragmatic_dialogue"),
        ("human/hails.txt", "navy protection hail", hails_en_db, hails_zh_db, "social_chronicle"),
        ("human/news.txt", "rnas travel advisory", news_en_db, news_zh_db, "engineering_crisis"),
        ("successors/successor hails.txt", "kaatrij friendly hail", succ_en_db, succ_zh_db, "pragmatic_dialogue"),
    ]

    for src_file, pname, en_db, zh_db, tag in phrase_specs:
        en_samples = [expand_phrase(pname, en_db, rng) for _ in range(5)]
        zh_old_samples = [expand_phrase(pname, zh_db, rng) for _ in range(5)]
        zh_new_samples = [expand_phrase(pname, CANDIDATE_PHRASE_DEFS, rng) for _ in range(5)]
        hits = query_rag(searcher, zh_old_samples[0], tag)

        sections.extend([
            f"### `{src_file}` :: `{pname}`",
            "**英文原文（5 次随机展开）：**",
            *[f"{i}. {x}" for i, x in enumerate(en_samples, 1)],
            "",
            "**当前旧译（5 次随机展开）：**",
            *[f"{i}. {x}" for i, x in enumerate(zh_old_samples, 1)],
            "",
            "**`style_rag` 召回参考：**",
            format_rag_md(hits),
            "",
            "**候选新译（5 次随机展开实测样本）：**",
            *[f"{i}. {x}" for i, x in enumerate(zh_new_samples, 1)],
            "",
        ])

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(sections) + "\n", encoding="utf-8")
    print(f"Generated {args.out} ({len(sections)} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

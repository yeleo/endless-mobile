#!/usr/bin/env python3
"""DeepSeek storyline export/import tool for 《沧茫星穹》.

Subcommands:
  list-arcs   Cluster data/ missions into storyline arcs and write ../state/storyline_arcs.md
  export      Export a storyline arc (--arc) or L2 lore file (--file) to DeepSeek prompts + manifests
  import      Parse DeepSeek reply, run 5-point gate checks, and write back to catalog + zh_data/
"""

from __future__ import annotations

import argparse
import heapq
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

TOOLS_L10N_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_L10N_DIR.parents[1]
WORKSPACE_ROOT = REPO_ROOT.parent
STYLE_RAG_DIR = REPO_ROOT / "tools" / "restyle_pipeline" / "style_rag"
SCRIPTS_DIR = REPO_ROOT / "scripts"

for _p in (str(TOOLS_L10N_DIR), str(STYLE_RAG_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from compile_zh_data import compile_file, load_catalog, sha256_text  # noqa: E402
from extract_and_audit import CATALOG_OUT, DATA_DIR, ZH_DATA_DIR, tokenize_line  # noqa: E402
from query import StyleRagSearcher  # noqa: E402
from audit_localization_cn import (  # noqa: E402
    COMPLIANCE_RULES,
    COMPLIANCE_WHITELIST,
    LOC_DIR,
    STYLE_RULES,
    ZH_UI_DIR,
    match_with_whitelist,
)

STATE_DIR = WORKSPACE_ROOT / "state"
ARCS_MD_PATH = STATE_DIR / "storyline_arcs.md"
OUTBOX_DIR = STATE_DIR / "deepseek_outbox"
INBOX_DIR = STATE_DIR / "deepseek_inbox"
GLOSSARY_PATH = LOC_DIR / "glossary.json"
STYLE_INDEX_DIR = STATE_DIR / "style_rag_index"

PLACEHOLDER_RE = re.compile(r"<[^>]+>|&\[[^\]]+\]")
MISSION_DONE_RE = re.compile(r'has\s+["`]([^"`]+?):(?:\s*(?:done|offered|active|failed))["`]')
HAS_FLAG_RE = re.compile(r'^\s*has\s+["`]([^"`]+)["`]\s*$')
SET_FLAG_RE = re.compile(r'^\s*set\s+["`]([^"`]+)["`]\s*$')
TIP_DISPLAY_RE = re.compile(r'^tip\s+"display name:\s*([^:]+):\s*(.+)"\s*$')
REPLY_BLOCK_RE = re.compile(
    r"<<<ID:([A-Za-z0-9_-]+)>>>\r?\n(.*?)\r?\n<<<END>>>",
    re.DOTALL,
)

THREE_BODY_MEMES: list[str] = [
    "不要回答",
    "黑暗森林",
    "二向箔",
    "降维打击",
    "给岁月以文明",
    "毁灭你，与你有何相干",
    "失去人性，失去很多",
    "面壁者",
    "破壁人",
    "执剑人",
    "智子",
    "水滴",
    "歌者",
    "三体",
    "叶文洁",
    "罗辑",
    "章北海",
    "程心",
    "维德",
    "阶梯计划",
    "红岸基地",
    "宇宙社会学",
    "猜疑链",
    "技术爆炸",
]

TRADITIONAL_VARIANT_CHARS = "杓裏後發臺鬱"

ENGINE_CONTROL_KEYWORDS = {
    "accept", "decline", "defer", "launch", "flee", "depart", "die",
    "goto", "label", "branch", "apply", "scene",
    "action", "condition", "has", "not", "set", "clear", "event",
    "give", "take", "fail", "name",
}


def is_non_text_engine_entry(entry: dict[str, Any]) -> bool:
    """Return True if a catalog/manifest entry is a non-translatable engine node or keyword."""
    field = entry.get("field", "")
    if field == "fail":
        return True
    if entry.get("mission_invisible") and field == "name":
        return True
    if (entry.get("en") or "").strip() in ENGINE_CONTROL_KEYWORDS:
        return True
    return False

STYLE_CONSTITUTION = """## 一、文风宪法与红线（必读）

1. **核心语感（80% 冷静航天/社会学白描 + 20% 尺度反差）**：
   - 采用冷峻、克制、工程化的现代中文叙事，像航行日志、调查报告与务实对话；避免情绪化感叹与廉价抒情。
   - 遇到宏大天体、废墟或文明尺度时，用精确的物理/时间/空间细节形成尺度反差，不要靠堆砌形容词渲染“震撼”。
2. **严禁文风跑偏**：
   - 严禁伪古风、武侠腔（如“吾邦”“彼等”“在下”“匪巢”“这厮”“切莫”“休要”“大侠”等）。
   - 严禁网语/口水话/翻译腔（如“硬核”“吐槽”“允许你”“的快慢”“加力燃烧室”等）。
   - **严禁玩三体梗**：禁止出现“不要回答”“黑暗森林”“降维打击”“给岁月以文明”“面壁者”“智子”“水滴”等三体专有名词或台词。
3. **本土合规与游戏名红线**：
   - 游戏名统一译为《沧茫星穹》（严禁出现“Endless Sky”或“无垠星天”）。
   - 严守国内合规红线：禁止政治敏感、现实宗教直译、血腥尸骸细节、色情低俗、毒品/贩奴/器官/恐袭/赌博及粗口脏话。
4. **工程格式铁律**：
   - **严禁改动任何尖括号或方括号占位符**（如 `<planet>`、`<first>`、`<last>`、`<payment>`、`<ship>`、`&[...]` 等），保持原样拼写与数量 100% 一致；**切勿在 `<planet>` 等占位符两侧随意添加多余半角空格**。
   - 术语口径补充：`Pirate` 在正式文档/航海日志中译为「星际海盗」，人物日常口语对话中可自然简称为「海盗」。
   - 严格保留原文多行段落结构；中文引号使用全角 `“”` 且必须成对闭合；仅输出下方要求的 `<<<ID:xxxx>>> ... <<<END>>>` 块，不要遗漏或合并任何 ID。"""


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def word_count(text: str) -> int:
    return len(text.split())


def parse_data_blocks(data_file: Path) -> list[dict[str, Any]]:
    """Parse top-level mission/conversation blocks and their dependency metadata."""
    lines = data_file.read_text(encoding="utf-8", errors="replace").splitlines()
    blocks: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    in_to_offer = False
    to_offer_indent = -1

    for idx, raw in enumerate(lines, 1):
        indent, toks, _ = tokenize_line(raw)
        if not toks:
            continue
        if indent == 0:
            if cur is not None:
                cur["end_line"] = idx - 1
                blocks.append(cur)
                cur = None
            in_to_offer = False
            if toks[0] in ("mission", "conversation") and len(toks) >= 2:
                cur = {
                    "kind": toks[0],
                    "name": toks[1],
                    "start_line": idx,
                    "end_line": len(lines),
                    "deps_missions": set(),
                    "deps_flags": set(),
                    "set_flags": set(),
                }
            continue

        if cur is None:
            continue

        if toks[0] == "to" and len(toks) >= 2 and toks[1] == "offer":
            in_to_offer = True
            to_offer_indent = indent
            continue
        if in_to_offer and indent <= to_offer_indent:
            in_to_offer = False

        if in_to_offer:
            m_done = MISSION_DONE_RE.search(raw)
            if m_done:
                cur["deps_missions"].add(m_done.group(1))
            else:
                m_flag = HAS_FLAG_RE.match(raw)
                if m_flag:
                    cur["deps_flags"].add(m_flag.group(1))
        else:
            m_set = SET_FLAG_RE.match(raw)
            if m_set:
                cur["set_flags"].add(m_set.group(1))

    if cur is not None:
        cur["end_line"] = len(lines)
        blocks.append(cur)

    return blocks


def topo_sort_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Topologically sort blocks within a file using mission/flag dependencies, breaking ties by line order."""
    n = len(blocks)
    if n <= 1:
        return blocks

    name_to_idx: dict[str, int] = {}
    flag_setters: dict[str, list[int]] = defaultdict(list)
    for i, b in enumerate(blocks):
        if b["kind"] == "mission":
            name_to_idx[b["name"]] = i
        for flg in b["set_flags"]:
            flag_setters[flg].append(i)

    adj: dict[int, set[int]] = defaultdict(set)
    indeg = [0] * n

    for i, b in enumerate(blocks):
        preds: set[int] = set()
        for dep_m in b["deps_missions"]:
            if dep_m in name_to_idx and name_to_idx[dep_m] != i:
                preds.add(name_to_idx[dep_m])
        for dep_f in b["deps_flags"]:
            for setter_idx in flag_setters.get(dep_f, []):
                if setter_idx != i and setter_idx < i:
                    preds.add(setter_idx)
        for p in preds:
            if i not in adj[p]:
                adj[p].add(i)
                indeg[i] += 1

    heap: list[int] = [i for i in range(n) if indeg[i] == 0]
    heapq.heapify(heap)
    order: list[int] = []
    seen = set()

    while heap:
        u = heapq.heappop(heap)
        order.append(u)
        seen.add(u)
        for v in sorted(adj[u]):
            indeg[v] -= 1
            if indeg[v] == 0:
                heapq.heappush(heap, v)

    # Append any cycle leftovers in original line order
    for i in range(n):
        if i not in seen:
            order.append(i)

    return [blocks[i] for i in order]


def extract_block_name(node_path: str) -> str:
    """Extract mission/conversation/planet/ship name from catalog node_path."""
    prefix, _, _rest = node_path.partition("/")
    if ":" in prefix:
        return prefix.split(":", 1)[1]
    return prefix


def collect_arcs(catalog: list[dict[str, Any]], max_words: int = 3000) -> list[dict[str, Any]]:
    """Cluster mission/conversation entries by file and sort missions topologically."""
    by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    filtered_by_file: Counter[str] = Counter()
    for entry in catalog:
        if entry["root"] in ("mission", "conversation"):
            if is_non_text_engine_entry(entry):
                filtered_by_file[entry["file"]] += 1
                continue
            by_file[entry["file"]].append(entry)

    # Detect stem collisions
    stem_counts = Counter(Path(f).stem for f in by_file)
    arcs: list[dict[str, Any]] = []

    for rel_file, entries in sorted(by_file.items()):
        if rel_file.startswith("_deprecated/"):
            continue
        data_file = DATA_DIR / rel_file
        if not data_file.is_file():
            continue

        blocks = parse_data_blocks(data_file)
        sorted_blocks = topo_sort_blocks(blocks)
        block_rank: dict[tuple[str, str], int] = {
            (b["kind"], b["name"]): idx for idx, b in enumerate(sorted_blocks)
        }

        def sort_key(e: dict[str, Any]) -> tuple[int, int]:
            bname = extract_block_name(e["node_path"])
            rank = block_rank.get((e["root"], bname))
            if rank is None:
                rank = block_rank.get(("mission", bname)) or block_rank.get(("conversation", bname)) or 999999
            return (rank, e["line"])

        ordered_entries = sorted(entries, key=sort_key)
        total_words = sum(word_count(e["en"]) for e in ordered_entries)
        batches = split_into_batches(ordered_entries, max_words=max_words)

        stem = Path(rel_file).stem
        arc_id = stem if stem_counts[stem] == 1 else f"{Path(rel_file).parent.name}/{stem}"
        mission_count = sum(1 for b in blocks if b["kind"] == "mission")

        arcs.append({
            "arc_id": arc_id,
            "slug": slugify(arc_id),
            "file": rel_file,
            "mission_count": mission_count,
            "node_count": len(ordered_entries),
            "total_words": total_words,
            "batch_count": len(batches),
            "filtered_count": filtered_by_file[rel_file],
            "entries": ordered_entries,
            "batches": batches,
        })

    arcs.sort(key=lambda a: (-a["total_words"], a["arc_id"]))
    return arcs


def split_into_batches(entries: list[dict[str, Any]], max_words: int = 3000) -> list[list[dict[str, Any]]]:
    """Group ordered entries into batches of ~max_words without splitting mid-mission/block."""
    if not entries:
        return []
    groups: list[list[dict[str, Any]]] = []
    cur_key: str | None = None
    cur_group: list[dict[str, Any]] = []
    for e in entries:
        bkey = f"{e['root']}:{extract_block_name(e['node_path'])}"
        if cur_key is not None and bkey != cur_key:
            groups.append(cur_group)
            cur_group = []
        cur_key = bkey
        cur_group.append(e)
    if cur_group:
        groups.append(cur_group)

    batches: list[list[dict[str, Any]]] = []
    cur_batch: list[dict[str, Any]] = []
    cur_words = 0

    for grp in groups:
        grp_words = sum(word_count(e["en"]) for e in grp)
        if cur_batch and cur_words + grp_words > max_words:
            batches.append(cur_batch)
            cur_batch = []
            cur_words = 0
        # If a single mission/block itself exceeds max_words * 1.35, split at entry level
        if not cur_batch and grp_words > int(max_words * 1.35):
            sub_batch: list[dict[str, Any]] = []
            sub_words = 0
            for e in grp:
                ew = word_count(e["en"])
                if sub_batch and sub_words + ew > max_words:
                    batches.append(sub_batch)
                    sub_batch = []
                    sub_words = 0
                sub_batch.append(e)
                sub_words += ew
            if sub_batch:
                cur_batch = sub_batch
                cur_words = sub_words
        else:
            cur_batch.extend(grp)
            cur_words += grp_words

    if cur_batch:
        batches.append(cur_batch)
    return batches


def load_term_tables() -> list[tuple[str, str, int]]:
    """Load (en_term, zh_term, priority) from glossary.json and display names*.txt."""
    terms: dict[str, tuple[str, int]] = {}

    if GLOSSARY_PATH.is_file():
        gdata = json.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))
        for sec, prio in (("governments", 10), ("core_terms", 9), ("categories", 8), ("damage_types", 7)):
            block = gdata.get(sec, {})
            if sec == "categories":
                for sub in block.values():
                    if isinstance(sub, dict):
                        for k, v in sub.items():
                            terms.setdefault(k, (v, prio))
            elif isinstance(block, dict):
                for k, v in block.items():
                    terms.setdefault(k, (v, prio))

    for p in sorted(ZH_UI_DIR.glob("display names*.txt")):
        lines = p.read_text(encoding="utf-8").splitlines()
        i = 0
        while i + 1 < len(lines):
            m = TIP_DISPLAY_RE.match(lines[i].strip())
            if m:
                en_name = m.group(2).strip()
                zh_line = lines[i + 1].strip()
                if len(zh_line) >= 2 and zh_line[0] in ('"', "`") and zh_line[-1] == zh_line[0]:
                    zh_name = zh_line[1:-1]
                    if len(en_name) >= 3:
                        terms.setdefault(en_name, (zh_name, 5))
                i += 2
            else:
                i += 1

    # Sort by priority desc, then length desc so longer phrases match meaningfully
    return sorted(((k, v[0], v[1]) for k, v in terms.items()), key=lambda x: (-x[2], -len(x[0]), x[0]))


def match_batch_terms(batch: list[dict[str, Any]], all_terms: list[tuple[str, str, int]], limit: int = 50) -> list[tuple[str, str]]:
    """Find up to `limit` glossary/display-name terms appearing in batch English text."""
    corpus = "\n".join(e["en"] for e in batch)
    corpus_lower = corpus.lower()
    hits: list[tuple[str, str]] = []
    seen_lower: set[str] = set()

    for en_term, zh_term, prio in all_terms:
        low = en_term.lower()
        if low in seen_lower:
            continue
        if prio <= 5:
            # Display names (planets, systems, ships, outfits) are proper nouns: match case-sensitively
            if en_term not in corpus:
                continue
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(en_term)}(?![A-Za-z0-9])", corpus):
                hits.append((en_term, zh_term))
                seen_lower.add(low)
        else:
            if low not in corpus_lower:
                continue
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(low)}(?![A-Za-z0-9])", corpus_lower):
                hits.append((en_term, zh_term))
                seen_lower.add(low)
        if len(hits) >= limit:
            break
    return hits


def truncate_excerpt(text: str, max_chars: int = 250) -> str:
    clean = " ".join(line.strip() for line in text.splitlines() if line.strip())
    if len(clean) <= max_chars:
        return clean
    cut = clean[:max_chars]
    for sep in ("。", "！", "？", "”"):
        pos = cut.rfind(sep)
        if pos >= int(max_chars * 0.6):
            return cut[: pos + 1]
    return cut + "…"


def retrieve_style_excerpts(
    batch: list[dict[str, Any]],
    hit_terms: list[tuple[str, str]],
    searcher: StyleRagSearcher | None,
) -> list[dict[str, Any]]:
    """Recall 2 Liu Cixin hard sci-fi excerpts matching the batch's scene."""
    if searcher is None:
        return []
    en_joined = " ".join(e["en"].lower() for e in batch)
    fields = Counter(e["field"] for e in batch)

    if any(w in en_joined for w in ("reactor", "engine", "hull", "shield", "damage", "sensor", "fuel", "overload")):
        tag = "engineering_crisis"
        seed_kw = "反应堆 引擎 推进 传感器 飞船 控制台 修复"
    elif any(w in en_joined for w in ("parliament", "council", "senate", "colony", "fleet", "treaty", "republic", "war")):
        tag = "social_chronicle"
        seed_kw = "人类 文明 政府 议会 舰队 殖民 秩序"
    elif any(w in en_joined for w in ("alien", "unknown", "signal", "wormhole", "ancient", "remnant")):
        tag = "alien_otherness"
        seed_kw = "外星 未知 信号 观察者 文明"
    elif fields.get("dialog", 0) + fields.get("choice", 0) >= len(batch) * 0.4:
        tag = "pragmatic_dialogue"
        seed_kw = "说道 汇报 命令 看着 飞船 航行"
    else:
        tag = "macro_cosmic"
        seed_kw = "宇宙 恒星 行星 轨道 深空 光年"

    zh_terms = " ".join(zh for _en, zh in hit_terms[:12])
    query_text = f"{seed_kw} {zh_terms}".strip()
    hits = searcher.search(query_text, tag=tag, top_k=2)
    if len(hits) < 2:
        hits = searcher.search(query_text, tag=None, top_k=2)
    return hits


def get_source_indent_map(rel_file: str) -> dict[int, int]:
    """Return mapping of 1-based line number -> leading whitespace tab/space count in data/<file>."""
    p = DATA_DIR / rel_file
    if not p.is_file():
        return {}
    res: dict[int, int] = {}
    for ln, raw in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        res[ln] = len(raw) - len(raw.lstrip("\t "))
    return res


def export_batches(
    arc_id: str,
    slug: str,
    batches: list[list[dict[str, Any]]],
    max_words: int,
    include_old: bool,
    outbox_dir: Path,
) -> list[tuple[Path, Path, int]]:
    outbox_dir.mkdir(parents=True, exist_ok=True)
    all_terms = load_term_tables()
    searcher = StyleRagSearcher(STYLE_INDEX_DIR) if STYLE_INDEX_DIR.is_dir() else None
    indent_cache: dict[str, dict[int, int]] = {}
    written: list[tuple[Path, Path, int]] = []

    for part_idx, batch in enumerate(batches, 1):
        part_tag = f"part{part_idx:02d}"
        prompt_path = outbox_dir / f"{slug}_{part_tag}.prompt.md"
        manifest_path = outbox_dir / f"{slug}_{part_tag}.manifest.json"

        hit_terms = match_batch_terms(batch, all_terms, limit=50)
        excerpts = retrieve_style_excerpts(batch, hit_terms, searcher)
        total_words = sum(word_count(e["en"]) for e in batch)

        # Build prompt
        lines: list[str] = [
            f"# 《沧茫星穹》DeepSeek 精修任务包：`{arc_id}` ({part_tag} / 共 {len(batches)} 批)",
            "",
            f"- 条目数：{len(batch)} 条 | 英文词数：约 {total_words} 词",
            "- 请直接通读上下文后，严格按文末格式输出全部译文块。",
            "",
            STYLE_CONSTITUTION,
            "",
            "## 二、本批动态命中术语表（严格统一译名）",
            "",
        ]
        if hit_terms:
            for en_t, zh_t in hit_terms:
                lines.append(f"- `{en_t}` → **{zh_t}**")
        else:
            lines.append("- （本批未命中特定专有名词，遵循常规航天/科幻术语即可）")

        lines.extend([
            "",
            "## 三、同场景大刘硬科幻语感参考（仅作语感校准，严禁照抄）",
            "",
        ])
        if excerpts:
            for i, ex in enumerate(excerpts, 1):
                src_name = ex["source"].replace(".txt", "")
                snip = truncate_excerpt(ex["text"], max_chars=250)
                lines.append(f"> **参考 {i}**（《{src_name}》，标签：`{', '.join(ex['tags'])}`）：{snip}")
                lines.append("")
        else:
            lines.append("> （未加载本地 style_rag 索引，请严格遵循文风宪法。）\n")

        lines.extend([
            "## 四、待翻译正文与输出格式要求",
            "",
            "请严格按照以下防碎裂格式逐条输出中文译文（可用 ```text 代码块包裹，但**绝不要使用 JSON**，也不要改动 `<<<ID:xxxx>>>` 与 `<<<END>>>` 标记）：",
            "",
            "```text",
            "<<<ID:0001>>>",
            "这里输出第 0001 条的中文译文",
            "<<<END>>>",
            "```",
            "",
            "### 待翻译条目列表",
            "",
        ])

        manifest_items: list[dict[str, Any]] = []
        for idx, entry in enumerate(batch, 1):
            short_id = f"{idx:04d}"
            rel_f = entry["file"]
            if rel_f not in indent_cache:
                indent_cache[rel_f] = get_source_indent_map(rel_f)
            indent_lvl = indent_cache[rel_f].get(entry["line"], 0)
            block_name = extract_block_name(entry["node_path"])
            indent_hint = f" | indent={indent_lvl}" if entry["field"] == "choice" else ""

            lines.append(f"# [{block_name}] ({entry['field']}{indent_hint})")
            if include_old and entry.get("zh"):
                old_one_line = entry["zh"].replace("\n", " / ")
                lines.append(f"# 参考旧译: {old_one_line}")
            lines.append(f"<<<ID:{short_id}>>>")
            lines.append(entry["en"])
            lines.append("<<<END>>>")
            lines.append("")

            manifest_items.append({
                "id": short_id,
                "file": entry["file"],
                "node_path": entry["node_path"],
                "line": entry["line"],
                "root": entry["root"],
                "field": entry["field"],
                "mission_name": block_name,
                "en_sha256": entry["en_sha256"],
                "en": entry["en"],
                "zh_old": entry.get("zh"),
            })

        prompt_path.write_text("\n".join(lines), encoding="utf-8")
        manifest_payload = {
            "schema_version": 1,
            "arc_id": arc_id,
            "part": part_idx,
            "total_parts": len(batches),
            "max_words": max_words,
            "total_words": total_words,
            "count": len(manifest_items),
            "items": manifest_items,
        }
        manifest_path.write_text(
            json.dumps(manifest_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        written.append((prompt_path, manifest_path, total_words))

    return written


def cmd_list_arcs(args: argparse.Namespace) -> int:
    catalog = json.loads(CATALOG_OUT.read_text(encoding="utf-8"))
    arcs = collect_arcs(catalog, max_words=args.max_words)

    md_lines = [
        "# 《沧茫星穹》故事线聚类清单 (Storyline Arcs)",
        "",
        f"- 故事线总数：**{len(arcs)}** 条",
        f"- 建议单批上限：**{args.max_words}** 英文词",
        "- 导出示例：`python endless-mobile/tools/l10n/deepseek_pack.py export --arc \"intro missions\"`",
        "",
        "| # | 故事线 ID (`--arc`) | 源文件 | 任务数 | 节点数 | 英文总词数 | 建议批次数 |",
        "|---:|---|---|---:|---:|---:|---:|",
    ]
    for idx, arc in enumerate(arcs, 1):
        md_lines.append(
            f"| {idx} | `{arc['arc_id']}` | `{arc['file']}` | {arc['mission_count']} | {arc['node_count']} | {arc['total_words']:,} | {arc['batch_count']} |"
        )

    ARCS_MD_PATH.parent.mkdir(parents=True, exist_ok=True)
    ARCS_MD_PATH.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    print(f"Wrote {len(arcs)} storyline arcs to {ARCS_MD_PATH}")
    print("Top 10 arcs by English word count:")
    for idx, arc in enumerate(arcs[:10], 1):
        print(
            f"  {idx:2d}. {arc['arc_id']:<32} | missions={arc['mission_count']:3d} | "
            f"words={arc['total_words']:6,d} | batches={arc['batch_count']:2d} | {arc['file']}"
        )
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    if not args.arc and not args.file:
        raise SystemExit("Must specify either --arc <storyline_id> or --file <relative_data_path>")

    catalog = json.loads(CATALOG_OUT.read_text(encoding="utf-8"))

    if args.arc:
        arcs = collect_arcs(catalog, max_words=args.max_words)
        q = args.arc.strip().lower()
        q_slug = slugify(q)
        matches = [
            a for a in arcs
            if a["arc_id"].lower() == q or a["slug"] == q_slug or a["file"].lower() == q
        ]
        if not matches:
            matches = [a for a in arcs if q in a["arc_id"].lower() or q_slug in a["slug"]]
        if not matches:
            raise SystemExit(f"Storyline arc not found: {args.arc!r}. Run list-arcs first.")
        if len(matches) > 1:
            names = ", ".join(m["arc_id"] for m in matches[:8])
            raise SystemExit(f"Ambiguous --arc {args.arc!r}; matches: {names}")
        arc = matches[0]
        written = export_batches(
            arc_id=arc["arc_id"],
            slug=arc["slug"],
            batches=arc["batches"],
            max_words=args.max_words,
            include_old=args.include_old,
            outbox_dir=OUTBOX_DIR,
        )
        print(
            f"Exported arc '{arc['arc_id']}' ({arc['file']}) -> {len(written)} batch(es) "
            f"(filtered {arc.get('filtered_count', 0)} non-text engine entries):"
        )
    else:
        rel_f = args.file.strip().replace("\\", "/")
        if rel_f.startswith("data/"):
            rel_f = rel_f[len("data/"):]
        raw_entries = [e for e in catalog if e["file"] == rel_f]
        entries = sorted(
            (e for e in raw_entries if not is_non_text_engine_entry(e)),
            key=lambda e: e["line"],
        )
        filtered_cnt = len(raw_entries) - len(entries)
        if not entries:
            raise SystemExit(f"No catalog entries found for file: {rel_f!r}")
        batches = split_into_batches(entries, max_words=args.max_words)
        arc_id = Path(rel_f).stem
        written = export_batches(
            arc_id=arc_id,
            slug=slugify(rel_f.replace(".txt", "")),
            batches=batches,
            max_words=args.max_words,
            include_old=args.include_old,
            outbox_dir=OUTBOX_DIR,
        )
        print(f"Exported file '{rel_f}' -> {len(written)} batch(es) (filtered {filtered_cnt} non-text engine entries):")

    for p_path, m_path, words in written:
        print(f"  - {p_path} ({words} words) | manifest: {m_path.name}")
    return 0


def parse_reply_blocks(raw_text: str) -> tuple[dict[str, str], list[str]]:
    """Fault-tolerant parser for <<<ID:xxxx>>> ... <<<END>>> blocks."""
    # Strip optional markdown code fences while keeping content
    cleaned_lines: list[str] = []
    for line in raw_text.splitlines():
        s = line.strip()
        if s.startswith("```"):
            continue
        cleaned_lines.append(line)
    cleaned = "\n".join(cleaned_lines)

    parsed: dict[str, str] = {}
    duplicates: list[str] = []
    for m in REPLY_BLOCK_RE.finditer(cleaned):
        item_id = m.group(1).strip()
        body = m.group(2).strip("\r\n")
        if item_id in parsed:
            duplicates.append(item_id)
        parsed[item_id] = body
    return parsed, duplicates


def validate_import(
    parsed: dict[str, str],
    duplicates: list[str],
    manifest: dict[str, Any],
) -> list[str]:
    """Run strict 4-gate pre-commit validation on parsed DeepSeek blocks."""
    errors: list[str] = []
    items: list[dict[str, Any]] = manifest["items"]
    expected_ids = [it["id"] for it in items]
    expected_set = set(expected_ids)
    actual_set = set(parsed.keys())

    # Gate 1: ID 100% alignment & non-empty
    if duplicates:
        errors.append(f"[Gate 1: ID Alignment] Duplicate IDs in reply: {sorted(set(duplicates))}")
    missing = sorted(expected_set - actual_set)
    extra = sorted(actual_set - expected_set)
    if missing:
        errors.append(f"[Gate 1: ID Alignment] Missing IDs ({len(missing)}): {missing[:15]}")
    if extra:
        errors.append(f"[Gate 1: ID Alignment] Unexpected extra IDs ({len(extra)}): {extra[:15]}")

    comp_compiled = {
        cat: re.compile("|".join(re.escape(w) for w in words))
        for cat, words in COMPLIANCE_RULES.items()
    }
    style_compiled = {
        cat: re.compile("|".join(re.escape(w) for w in words))
        for cat, words in STYLE_RULES.items()
    }
    meme_re = re.compile("|".join(re.escape(w) for w in THREE_BODY_MEMES))
    trad_re = re.compile(f"[{TRADITIONAL_VARIANT_CHARS}]")

    for it in items:
        sid = it["id"]
        if sid not in parsed:
            continue
        zh = parsed[sid]
        en = it["en"]

        if en.strip() and not zh.strip():
            errors.append(f"[Gate 1: Empty] ID:{sid} ({it['node_path']}) has empty translation")
            continue

        # Backward compatibility: legacy manifests may contain non-text engine nodes/keywords;
        # pass them through cleanly as long as translation stays identical to English.
        if is_non_text_engine_entry(it) and zh.strip() == en.strip():
            continue

        # Gate 2: Placeholder 100% match
        en_phs = Counter(PLACEHOLDER_RE.findall(en))
        zh_phs = Counter(PLACEHOLDER_RE.findall(zh))
        if en_phs != zh_phs:
            errors.append(
                f"[Gate 2: Placeholders] ID:{sid} ({it['node_path']}) mismatch: "
                f"EN={dict(en_phs)} vs ZH={dict(zh_phs)}"
            )

        # Gate 3: Compliance, title, Three-Body memes, wuxia/slang/wrong_terms
        if "Endless Sky" in zh or "无垠星天" in zh:
            errors.append(f"[Gate 3: Game Title] ID:{sid} contains banned title ('Endless Sky' / '无垠星天')")

        for cat, rx in comp_compiled.items():
            hits = rx.findall(zh)
            real = sorted({h for h in hits if match_with_whitelist(zh, h)})
            if real:
                errors.append(f"[Gate 3: Compliance/{cat}] ID:{sid} hit {real}")

        for cat, rx in style_compiled.items():
            hits = sorted(set(rx.findall(zh)))
            if hits:
                errors.append(f"[Gate 3: Style/{cat}] ID:{sid} hit {hits}")

        meme_hits = sorted(set(meme_re.findall(zh)))
        if meme_hits:
            errors.append(f"[Gate 3: ThreeBodyMeme] ID:{sid} hit {meme_hits}")

        if trad_re.search(zh):
            chars = sorted(set(trad_re.findall(zh)))
            errors.append(f"[Gate 3: VariantGlyph] ID:{sid} has traditional/variant chars {chars}")

        # Gate 4: Chinese double quote pairing
        if zh.count("\u201c") != zh.count("\u201d"):
            errors.append(
                f"[Gate 4: Quotes] ID:{sid} unpaired double quotes "
                f"(open={zh.count(chr(0x201c))}, close={zh.count(chr(0x201d))})"
            )

    return errors


def cmd_import(args: argparse.Namespace) -> int:
    inbox_path: Path = args.inbox
    manifest_path: Path = args.manifest
    if not inbox_path.is_file():
        raise SystemExit(f"Inbox file not found: {inbox_path}")
    if not manifest_path.is_file():
        raise SystemExit(f"Manifest file not found: {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_reply = inbox_path.read_text(encoding="utf-8")
    parsed, duplicates = parse_reply_blocks(raw_reply)
    errors = validate_import(parsed, duplicates, manifest)

    if errors:
        print(f"IMPORT REJECTED ({len(errors)} validation error(s)):")
        for err in errors[:30]:
            print("  -", err)
        if len(errors) > 30:
            print(f"  ... and {len(errors) - 30} more error(s).")
        return 1

    print(f"Validation PASSED: {len(parsed)}/{manifest['count']} blocks verified for arc '{manifest['arc_id']}' part {manifest['part']}.")
    if args.dry_run:
        print("[DRY-RUN] Skipping catalog update, compile_zh_data, verify_zh_data, and audit_localization_cn.")
        return 0

    # Gate 5: Update catalog (locked), recompile affected zh_data, and run regression checks
    catalog = json.loads(CATALOG_OUT.read_text(encoding="utf-8"))
    cat_index: dict[tuple[str, str], dict[str, Any]] = {
        (e["file"], e["node_path"]): e for e in catalog
    }

    affected_files: set[str] = set()
    for it in manifest["items"]:
        key = (it["file"], it["node_path"])
        entry = cat_index.get(key)
        if entry is None:
            if is_non_text_engine_entry(it) and parsed[it["id"]].strip() == it["en"].strip():
                continue
            raise SystemExit(f"Catalog entry missing for {key}")
        if entry["en_sha256"] != it["en_sha256"]:
            raise SystemExit(
                f"Upstream hash mismatch for {key}: catalog={entry['en_sha256']} vs manifest={it['en_sha256']}"
            )
        entry["zh"] = parsed[it["id"]]
        entry["status"] = "locked"
        affected_files.add(it["file"])

    CATALOG_OUT.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Updated {len(manifest['items'])} entries (status='locked') in {CATALOG_OUT}")

    # Recompile affected zh_data files using compile_zh_data
    by_npath, by_line = load_catalog(CATALOG_OUT)
    for rel_posix in sorted(affected_files):
        data_file = DATA_DIR / rel_posix
        compiled, stats = compile_file(
            data_file,
            rel_posix,
            by_npath.get(rel_f := rel_posix, {}),
            by_line.get(rel_f, {}),
        )
        out_path = ZH_DATA_DIR / rel_posix
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(compiled, encoding="utf-8")
        print(f"Compiled {rel_posix}: nodes={stats['nodes']} translated={stats['translated']}")

    # Run regression checks
    for script_path in (
        SCRIPTS_DIR / "verify_zh_data.py",
        SCRIPTS_DIR / "audit_localization_cn.py",
    ):
        print(f"Running {script_path.name}...")
        proc = subprocess.run([sys.executable, str(script_path)], check=False)
        if proc.returncode != 0:
            raise SystemExit(f"Regression check failed: {script_path.name} (rc={proc.returncode})")

    print("Import & regression verification completed cleanly.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DeepSeek storyline export/import tool for 《沧茫星穹》")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list-arcs", help="Cluster missions into storyline arcs and write storyline_arcs.md")
    p_list.add_argument("--max-words", type=int, default=3000, help="Target English words per batch (default: 3000)")

    p_exp = sub.add_parser("export", help="Export a storyline arc or L2 file into DeepSeek prompt + manifest")
    p_exp.add_argument("--arc", help="Storyline arc ID (from list-arcs)")
    p_exp.add_argument("--file", help="Relative path under data/ (e.g. 'human/planets.txt')")
    p_exp.add_argument("--max-words", type=int, default=3000, help="Target English words per batch (default: 3000)")
    p_exp.add_argument("--include-old", action="store_true", help="Include old translation as # comment")

    p_imp = sub.add_parser("import", help="Validate and import DeepSeek reply using sidecar manifest")
    p_imp.add_argument("inbox", type=Path, help="Path to saved DeepSeek reply text file")
    p_imp.add_argument("--manifest", type=Path, required=True, help="Path to sidecar .manifest.json")
    p_imp.add_argument("--dry-run", action="store_true", help="Validate only without modifying catalog or zh_data/")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "list-arcs":
        return cmd_list_arcs(args)
    if args.command == "export":
        return cmd_export(args)
    if args.command == "import":
        return cmd_import(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Build offline BM25 + TF-IDF hybrid index from fiction/ 51 Liu Cixin texts.

Outputs index artifacts to ../state/style_rag_index/ (outside Git repo).
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKSPACE_ROOT = REPO_ROOT.parent
FICTION_DIR = WORKSPACE_ROOT / "fiction"
DEFAULT_INDEX_DIR = WORKSPACE_ROOT / "state" / "style_rag_index"

# Curated core hard sci-fi whitelist (cold, cosmic, engineering-focused works;
# excludes juvenile/satirical/fantasy/early-experimental pieces that skew tone).
HARD_SCIFI_WHITELIST: frozenset[str] = frozenset({
    "1999-2-微观尽头.txt",
    "1999-3-宇宙坍缩.txt",
    "1999-4-带上她的眼晴.txt",
    "2000-1-地火.txt",
    "2000-2-流浪地球.txt",
    "2001-1-乡村教师.txt",
    "2001-2-微纪元.txt",
    "2001-5a-全频带阻塞干扰·中国版.txt",
    "2001-5b-全频带阻塞干扰·俄罗斯版.txt",
    "2002-3-中国太阳.txt",
    "2002-5-朝闻道(爱因斯坦赤道).txt",
    "2002-6-吞食者.txt",
    "2003-3-地球大炮(深井).txt",
    "2003-4-思想者.txt",
    "2004-2-球状闪电.txt",
    "2004-2-镜子.txt",
    "2006-1-山.txt",
    "2006-三体.txt",
    "2008-三体2黑暗森林.txt",
    "2010-3-时间移民.txt",
    "2010-三体3死神永生.txt",
    "2018-1-黄金原野.txt",
})

BOILERPLATE_RE = re.compile(
    r"(目录|版权所有|出版社|ISBN|字数[:：]|校对[:：]|排版[:：]|电子书|仅供试读|http://|https://|www\.|\.txt$)"
)
CHAPTER_HDR_RE = re.compile(
    r"^(第[一二三四五六七八九十百千万零0-9]+[章节部卷回篇]|序言|序章|尾声|后记|引子|契子|\d+[\.、]?$|[*=\-—]{3,})$"
)
SENT_SPLIT_RE = re.compile(r"(?<=[。！？…])")
CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
ASCII_TOK_RE = re.compile(r"[a-z0-9]+")

SCENE_RULES: dict[str, list[str]] = {
    "macro_cosmic": [
        "宇宙", "星系", "光年", "恒星", "黑洞", "奇点", "维度", "引力", "红移",
        "脉冲", "星云", "天体", "太阳系", "银河", "光速", "虫洞", "时空", "坍缩",
        "膨胀", "超新星", "太空", "深空", "星海", "行星", "轨道", "天文", "光锥",
    ],
    "engineering_crisis": [
        "反应堆", "引擎", "推进", "冷却", "过载", "警报", "辐射", "舱壁", "真空",
        "泄压", "故障", "修复", "参数", "传感器", "能量", "聚变", "对接", "结构",
        "临界", "仪表", "液氦", "散热", "加速", "飞船", "控制台", "系统", "功率",
        "燃料", "激光", "电磁", "护盾", "天线", "计算机", "程序",
    ],
    "pragmatic_dialogue": [
        "说道", "问道", "答道", "低声", "冷冷", "汇报", "下令", "命令", "回答",
        "沉默", "看着", "摇头", "点头", "说：", "问：", "道：", "“", "”",
    ],
    "social_chronicle": [
        "人类", "文明", "社会", "政府", "议会", "历史", "纪元", "城市", "舰队",
        "民众", "战争", "秩序", "法令", "时代", "殖民", "迁徙", "世代", "记忆",
        "档案", "公约", "地球", "联合", "国家", "世界", "人民", "计划", "组织",
    ],
    "bleak_coda": [
        "寂静", "黑暗", "冰冷", "终结", "灭绝", "消逝", "墓碑", "荒芜", "余烬",
        "孤独", "漫长", "永恒", "微弱", "尘埃", "熄灭", "沉寂", "尽头", "死亡",
        "残骸", "废墟", "死寂", "幽暗", "苍白", "寒冷", "虚无",
    ],
    "alien_otherness": [
        "异星", "外星", "未知", "非人", "信号", "信息素", "触须", "智能", "硅基",
        "碳基", "意识", "矩阵", "不可理解", "异质", "观察者", "母舰", "物种",
        "声呐", "三体", "智子", "降维", "二向箔", "水滴", "歌者", "边缘世界",
    ],
}


def tokenize_zh(text: str) -> list[str]:
    """Extract CJK unigrams + bigrams and lowercase ASCII/digit tokens."""
    tokens: list[str] = []
    cjk_seq = CJK_CHAR_RE.findall(text)
    tokens.extend(cjk_seq)
    for i in range(len(cjk_seq) - 1):
        tokens.append(cjk_seq[i] + cjk_seq[i + 1])
    tokens.extend(ASCII_TOK_RE.findall(text.lower()))
    return tokens


def clean_paragraphs(text: str) -> list[str]:
    """Strip boilerplate, TOC, chapter headers, and short fragmented lines."""
    paras: list[str] = []
    for raw in text.splitlines():
        s = raw.strip().replace("\u3000", " ").strip()
        if not s:
            continue
        if BOILERPLATE_RE.search(s) or CHAPTER_HDR_RE.match(s):
            continue
        if len(s) < 15 and "“" not in s and '"' not in s:
            continue
        paras.append(s)
    return paras


def split_long_paragraph(para: str, min_len: int = 300, max_len: int = 600) -> list[str]:
    """Split a long paragraph into 300-600 char sentence-aligned chunks."""
    if len(para) <= max_len:
        return [para]
    sents = [x for x in SENT_SPLIT_RE.split(para) if x]
    chunks: list[str] = []
    buf = ""
    for sent in sents:
        if buf and len(buf) + len(sent) > max_len and len(buf) >= min_len:
            chunks.append(buf)
            buf = sent
        else:
            buf += sent
    if buf:
        if chunks and len(buf) < 180 and len(chunks[-1]) + len(buf) <= 680:
            chunks[-1] += buf
        else:
            chunks.append(buf)
    return chunks


def chunk_paragraphs(paras: list[str], min_len: int = 300, max_len: int = 600) -> list[str]:
    """Group paragraphs into 300-600 char coherent chunks."""
    expanded: list[str] = []
    for p in paras:
        expanded.extend(split_long_paragraph(p, min_len=min_len, max_len=max_len))

    chunks: list[str] = []
    buf = ""
    for p in expanded:
        if not buf:
            buf = p
            continue
        if len(buf) + 1 + len(p) <= max_len:
            buf = buf + "\n" + p
        else:
            if len(buf) >= min_len:
                chunks.append(buf)
                buf = p
            else:
                # Allow slight overflow to avoid undersized chunk
                if len(buf) + 1 + len(p) <= 680:
                    buf = buf + "\n" + p
                    chunks.append(buf)
                    buf = ""
                else:
                    chunks.append(buf)
                    buf = p
    if buf:
        if chunks and len(buf) < 180 and len(chunks[-1]) + 1 + len(buf) <= 680:
            chunks[-1] = chunks[-1] + "\n" + buf
        elif len(buf) >= 150:
            chunks.append(buf)
    return chunks


def tag_chunk(text: str) -> list[str]:
    """Assign 1-3 deterministic scene tags based on keyword & dialogue features."""
    scores: dict[str, int] = {}
    for tag, kws in SCENE_RULES.items():
        score = sum(text.count(kw) for kw in kws)
        if tag == "pragmatic_dialogue":
            quote_cnt = text.count("“") + text.count("”")
            if quote_cnt >= 4:
                score += quote_cnt
        if score > 0:
            scores[tag] = score

    if not scores:
        return ["pragmatic_dialogue" if text.count("“") >= 2 else "social_chronicle"]

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    top_score = ranked[0][1]
    tags = [ranked[0][0]]
    for tag, sc in ranked[1:3]:
        if sc >= max(2, int(top_score * 0.5)):
            tags.append(tag)
    return tags


def build_index(fiction_dir: Path, out_dir: Path, use_whitelist: bool = True) -> dict[str, Any]:
    all_files = sorted(fiction_dir.rglob("*.txt"))
    if use_whitelist:
        files = [f for f in all_files if f.name in HARD_SCIFI_WHITELIST]
    else:
        files = all_files
    if not files:
        raise SystemExit(f"No .txt files found in {fiction_dir}")

    chunks: list[dict[str, Any]] = []
    tag_dist: Counter[str] = Counter()
    primary_dist: Counter[str] = Counter()

    for fpath in files:
        raw = fpath.read_text(encoding="utf-8", errors="replace")
        paras = clean_paragraphs(raw)
        file_chunks = chunk_paragraphs(paras, min_len=300, max_len=600)
        rel_name = fpath.relative_to(fiction_dir).as_posix()
        for idx, ctext in enumerate(file_chunks):
            tags = tag_chunk(ctext)
            for t in tags:
                tag_dist[t] += 1
            primary_dist[tags[0]] += 1
            chunks.append({
                "id": len(chunks),
                "source": rel_name,
                "chunk_idx": idx,
                "char_len": len(ctext),
                "tags": tags,
                "primary_tag": tags[0],
                "text": ctext,
            })

    # Build BM25 + TF-IDF statistics
    n_docs = len(chunks)
    df: Counter[str] = Counter()
    doc_tfs: list[dict[str, int]] = []
    doc_lens: list[int] = []

    for ch in chunks:
        toks = tokenize_zh(ch["text"])
        tf = Counter(toks)
        doc_tfs.append(dict(tf))
        doc_lens.append(len(toks))
        for term in tf:
            df[term] += 1

    avgdl = sum(doc_lens) / max(1, n_docs)

    # Inverted index: term -> list of [doc_id, tf]
    postings: dict[str, list[list[int]]] = defaultdict(list)
    for doc_id, tf in enumerate(doc_tfs):
        for term, freq in tf.items():
            postings[term].append([doc_id, freq])

    # Compute L2 norms for TF-IDF cosine component
    idf_map: dict[str, float] = {}
    doc_norms: list[float] = [0.0] * n_docs
    for term, freq_df in df.items():
        idf = math.log((n_docs + 1.0) / (freq_df + 1.0)) + 1.0
        idf_map[term] = round(idf, 6)
        for doc_id, tf_val in postings[term]:
            w = (1.0 + math.log(tf_val)) * idf
            doc_norms[doc_id] += w * w
    doc_norms = [round(math.sqrt(x), 6) if x > 0 else 1.0 for x in doc_norms]

    out_dir.mkdir(parents=True, exist_ok=True)
    chunks_path = out_dir / "chunks.jsonl"
    with chunks_path.open("w", encoding="utf-8") as fh:
        for ch in chunks:
            fh.write(json.dumps(ch, ensure_ascii=False) + "\n")

    index_payload = {
        "n_docs": n_docs,
        "avgdl": avgdl,
        "doc_lens": doc_lens,
        "doc_norms": doc_norms,
        "df": dict(df),
        "idf": idf_map,
        "postings": dict(postings),
    }
    with gzip.open(out_dir / "bm25_tfidf_index.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(index_payload, fh, ensure_ascii=False)

    meta = {
        "whitelist_enabled": use_whitelist,
        "total_corpus_files": len(all_files),
        "source_files": len(files),
        "total_chunks": n_docs,
        "avg_char_len": round(sum(c["char_len"] for c in chunks) / max(1, n_docs), 1),
        "primary_tag_distribution": dict(primary_dist.most_common()),
        "multi_tag_distribution": dict(tag_dist.most_common()),
    }
    (out_dir / "index_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta


def main() -> int:
    parser = argparse.ArgumentParser(description="Build offline BM25+TF-IDF index for fiction/ corpus")
    parser.add_argument("--fiction-dir", type=Path, default=FICTION_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_INDEX_DIR)
    parser.add_argument(
        "--no-whitelist",
        action="store_true",
        help="Disable hard sci-fi whitelist and index all fiction/*.txt files",
    )
    args = parser.parse_args()

    meta = build_index(args.fiction_dir, args.out_dir, use_whitelist=not args.no_whitelist)
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

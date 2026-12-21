#!/usr/bin/env python3
"""Zero-token static QA for the Chinese localization overlay.

Checks: (1) <tag>/&[tag] integrity, (2) font coverage + CJK glyph count,
(3) phrase expansion samples, (4) narrow-screen UI text overflow warning.
Writes ../state/qa_static_report.md and ../state/qa_phrase_samples.txt.
Usage: python scripts/qa_static_check.py [--seed N] [--samples N]
"""
import argparse
import random
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT.parent / "state"
LOC = ROOT / "localization"
DATA = ROOT / "data"
ZH_DATA = LOC / "zh_data"
ZH_UI = LOC / "zh_ui"
UI_FILES = [
    ZH_UI / "interfaces.txt",
    ROOT / "android/app/src/main/assets/endless-sky-data/plugins/compact_layout/data/interfaces.txt",
]
FONTS = [DATA / "SourceHanSansCN-Regular.otf"]

TAG_RE = re.compile(r"<[A-Za-z_][^<>\n]{0,40}>|&\[[^\]\n]*\]")

# Literal prose angle-bracket strings translated into Chinese (not ES substitution tags)
PROSE_ANGLE_WHITELIST = {
    "persons.txt": {"<Transmission disrupted at source>", "<Incoherent signal>"},
}

# Legitimate ES substitution tags added to localized mission names in job files
EXTRA_TAG_WHITELIST = {
    "hai/hai jobs.txt": {"<planet>": 4},
    "human/jobs.txt": {"<planet>": 4},
    "human/near earth jobs.txt": {"<planet>": 1},
    "human/syndicate jobs.txt": {"<planet>": 3, "<planet stopovers>": 1},
}


def read(p):
    return p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")


def tokenize(line):
    """Return [(text, quoted)] tokens of an ES data line (without indentation)."""
    out, i, n = [], 0, len(line)
    while i < n:
        c = line[i]
        if c in " \t":
            i += 1
        elif c in "\"`":
            j = line.find(c, i + 1)
            if j < 0:
                j = n
            out.append((line[i + 1:j], True))
            i = j + 1
        elif c == "#":
            break
        else:
            j = i
            while j < n and line[j] not in " \t":
                j += 1
            out.append((line[i:j], False))
            i = j
    return out


def code_lines(text):
    for no, raw in enumerate(text.split("\n"), 1):
        s = raw.lstrip("\t ")
        if not s or s.startswith("#"):
            continue
        yield no, len(raw) - len(s), s


# ---------------------------------------------------------------- check 1
def check_tags(report):
    pairs = []
    for p in sorted(ZH_DATA.rglob("*.txt")):
        rel = p.relative_to(ZH_DATA)
        pairs.append((DATA / rel, p, str(rel)))
    for p in sorted(ZH_UI.glob("*.txt")):
        pairs.append((DATA / "_ui" / p.name, p, "_ui/" + p.name))
    issues, checked, skipped = [], 0, []
    for en, zh, rel in pairs:
        if not en.exists():
            skipped.append(rel)
            continue
        checked += 1

        def tags(path):
            c = Counter()
            for _, _, s in code_lines(read(path)):
                c.update(TAG_RE.findall(s))
            return c
        a, b = tags(en), tags(zh)
        rel_posix = rel.replace("\\", "/")
        for literal in PROSE_ANGLE_WHITELIST.get(rel_posix, ()):
            a.pop(literal, None)
        for tag, allowed_extra in EXTRA_TAG_WHITELIST.get(rel_posix, {}).items():
            if b[tag] - a[tag] == allowed_extra:
                b[tag] = a[tag]
        if a == b:
            continue
        missing = a - b
        extra = b - a
        issues.append((rel, dict(missing), dict(extra)))
    total_missing = sum(sum(m.values()) for _, m, _ in issues)
    total_extra = sum(sum(e.values()) for _, _, e in issues)
    report.append("## 1. 占位符/宏完整性\n")
    report.append(f"- 比对文件对: {checked}（无英文对应跳过 {len(skipped)}）；含差异文件: {len(issues)}；缺失标签 {total_missing}，多出/误拼标签 {total_extra}\n")
    for rel, m, e in issues:
        report.append(f"- `{rel}`: 缺失 {m or '-'} | 多出 {e or '-'}")
    if skipped:
        report.append("\n无英文对应文件（跳过）: " + ", ".join(f"`{s}`" for s in skipped[:30]))
    report.append("")
    return checked, len(issues), total_missing, total_extra, issues


# ---------------------------------------------------------------- check 2
def check_fonts(report):
    chars = Counter()
    files = [p for p in LOC.rglob("*") if p.is_file() and p.suffix in (".txt", ".json")]
    for extra in UI_FILES:
        if extra.exists():
            files.append(extra)
    for cpp_name in ("AegisPlatinum.cpp", "LiveryPanel.cpp", "IntelPanel.cpp"):
        cp = ROOT / "source" / cpp_name
        if cp.exists():
            files.append(cp)
    where = defaultdict(set)
    for p in files:
        for ch in read(p):
            if ord(ch) > 127:
                chars[ch] += 1
                if len(where[ch]) < 3:
                    where[ch].add(p.name)
    cmap = set()
    status = "ok"
    try:
        from fontTools.ttLib import TTFont
        for f in FONTS:
            if f.exists():
                cmap |= set(TTFont(str(f), lazy=True).getBestCmap().keys())
            else:
                status = f"字体缺失: {f.name}"
    except ImportError:
        status = "fontTools 未安装（pip install fonttools），仅统计字符数"
    cjk = [c for c in chars if 0x4E00 <= ord(c) <= 0x9FFF or 0x3400 <= ord(c) <= 0x4DBF or 0xF900 <= ord(c) <= 0xFAFF]
    missing = [c for c in chars if cmap and ord(c) not in cmap and not c.isspace() and ord(c) not in (0x200B, 0xFE0F)]
    report.append("## 2. 字体缺字与去重字符\n")
    report.append(f"- 扫描文件: {len(files)}；去重非 ASCII 字符: {len(chars)}；其中去重汉字: {len(cjk)}；字体检查状态: {status}")
    report.append(f"- 未被 SourceHanSansCN+Ubuntu 覆盖的字符: {len(missing)}")
    for c in sorted(missing, key=lambda x: -chars[x])[:50]:
        report.append(f"  - U+{ord(c):04X} `{c}` ×{chars[c]} ({', '.join(sorted(where[c]))})")
    report.append(f"- GL_R8 图集压力参考: 14px/18px 两档字号 × {len(cjk)} 汉字；按每字 ≈20×20 px 估算，单档约 {len(cjk) * 400 / 1e6:.2f} MP（2048² 图集≈4.2MP 可容纳 ≈{2048*2048//400} 字）。\n")
    return len(chars), len(cjk), len(missing)


# ---------------------------------------------------------------- check 3
REPLACES = []
PHRASE_ANOM = {}
LONG = []


def parse_phrases():
    """name -> list of parts; part = ('word', [choice]) | ('phrase', name); choice = str | ('ref', name)."""
    phrases, srcs = {}, {}
    REPLACES.clear()
    for p in sorted(ZH_DATA.rglob("*.txt")):
        rel = str(p.relative_to(ZH_DATA))
        cur = word = None
        in_replace = False
        for no, ind, s in code_lines(read(p)):
            t = tokenize(s)
            if not t:
                continue
            if ind == 0:
                cur = word = None
                if t[0][0] == "phrase" and len(t) >= 2:
                    cur = t[1][0]
                    phrases.setdefault(cur, [])
                    srcs.setdefault(cur, rel)
            elif cur is not None and ind == 1:
                word = None
                in_replace = t[0][0] == "replace"
                if t[0][0] == "word":
                    word = []
                    phrases[cur].append(("word", word))
                elif t[0][0] == "phrase" and len(t) >= 2:
                    phrases[cur].append(("phrase", t[1][0]))
                elif t[0][0] == "phrase":  # bare `phrase` node: children are weighted phrase refs
                    word = []
                    phrases[cur].append(("refs", word))
            elif cur is not None and ind == 2 and word is None and in_replace:
                REPLACES.append((cur, rel, no, [x[0] for x in t]))
            elif cur is not None and ind == 2 and word is not None and phrases[cur][-1][0] == "refs":
                word.append(("ref", t[0][0]))
            elif cur is not None and ind == 2 and word is not None:
                if t[0][0] == "phrase" and not t[0][1] and len(t) >= 2:
                    word.append(("ref", t[1][0]))
                else:
                    word.append(t[0][0])
    return phrases, srcs


def expand(name, phrases, rng, depth=0, unresolved=None):
    if depth > 8 or name not in phrases:
        if unresolved is not None:
            unresolved.add(name)
        return f"<?{name}>"
    out = []
    for kind, val in phrases[name]:
        if kind == "phrase":
            out.append(expand(val, phrases, rng, depth + 1, unresolved))
        elif val:
            c = rng.choice(val)  # ("word" and "refs" parts both pick one choice)
            out.append(expand(c[1], phrases, rng, depth + 1, unresolved) if isinstance(c, tuple) else c)
    return "".join(out)


def check_phrases(report, seed, total):
    phrases, srcs = parse_phrases()
    groups = [("hails", "hail", 30), ("news", "news", 25), ("names", "names", 25), ("dialog phrases", "dialog phrases", 25), ("others", "", 15)]
    scale = total / 120.0
    rng = random.Random(seed)
    lines = [f"# phrase 抽样展开 seed={seed}（<tag> 为运行时占位符，保持原样）", ""]
    unresolved = set()
    counts = {}
    used = set()
    for label, key, n in groups:
        if key:
            names = [k for k, f in srcs.items() if key in f.lower() or (label == "hails" and "hail" in k.lower())]
        else:
            names = [k for k in srcs if k not in used]
        names = sorted(set(names) - used)
        n = max(1, round(n * scale))
        picks = rng.sample(names, min(n, len(names))) if names else []
        # top up with repeated draws (different random words) if fewer phrases than quota
        while names and len(picks) < n:
            picks.append(rng.choice(names))
        counts[label] = len(picks)
        lines.append(f"## {label} ({len(picks)})")
        for nm in picks:
            used.add(nm)
            lines.append(f"[{srcs[nm]}] {nm}\n    {expand(nm, phrases, rng, unresolved=unresolved)}")
        lines.append("")
    # every phrase expanded at least once -> anomaly scan
    spaced, english, empty = [], [], []
    cjk_gap = re.compile(r"[\u4e00-\u9fff] +[\u4e00-\u9fff]")
    eng = re.compile(r"[A-Za-z]{3,}")
    arng = random.Random(seed + 1)
    for nm in sorted(phrases):
        for _ in range(3):
            txt = expand(nm, phrases, arng, unresolved=unresolved)
            plain = TAG_RE.sub("", txt)
            if not txt.strip():
                empty.append((nm, srcs[nm]))
            if cjk_gap.search(plain):
                spaced.append((nm, srcs[nm], cjk_gap.search(plain).group(0)))
            if eng.search(plain) and re.search(r"[\u4e00-\u9fff]", plain):
                english.append((nm, srcs[nm], eng.search(plain).group(0)))
    spaced = list(dict.fromkeys(spaced)); english = list(dict.fromkeys(english)); empty = list(dict.fromkeys(empty))
    rep_en = [(n, f, ln, tk) for n, f, ln, tk in REPLACES if any(eng.search(x) for x in tk)]
    (STATE / "qa_phrase_samples.txt").write_text("\n".join(lines), encoding="utf-8")
    PHRASE_ANOM.update(spaced=spaced, english=english, empty=empty, rep_en=rep_en, replaces=len(REPLACES))
    report.append("## 3. phrase 抽样展开\n")
    report.append(f"- 解析 phrase 总数: {len(phrases)}；导出样本: {sum(counts.values())} {counts}；未解析引用(外部/运行时): {len(unresolved)} {sorted(unresolved)[:10]}")
    report.append(f"- 全部 {len(phrases)} 条 phrase 各展开 3 次做异常扫描；`replace` 规则 {len(REPLACES)} 条")
    report.append(f"- 汉字间夹半角空格: {len(spaced)}；展开含英文单词: {len(english)}；展开为空: {len(empty)}；replace 含英文: {len(rep_en)}")
    for title, items in (("汉字间夹空格", spaced), ("展开含英文", english), ("展开为空", empty), ("replace 含英文", rep_en)):
        if items:
            report.append(f"\n### 异常: {title}")
            for it in items[:60]:
                report.append("- " + " | ".join(f"`{x}`" for x in it))
    report.append("- 抽样明细见 `state/qa_phrase_samples.txt`\n")
    return len(phrases), sum(counts.values()), len(unresolved)


# ---------------------------------------------------------------- check 4
def est_px(text, size=14):
    return sum(size if ord(c) > 0x2E80 or 0xFF00 <= ord(c) <= 0xFFEF else size * 0.5 for c in text)


def clean_label(s):
    return re.sub(r"\[_.\]", "", s).replace("_", "")


def check_width(report):
    rows = []
    for f in UI_FILES:
        if not f.exists():
            continue
        lines = read(f).split("\n")
        for i, raw in enumerate(lines):
            s = raw.strip()
            t = tokenize(s)
            if not t or t[0][0] not in ("button", "label", "string") or t[0][1]:
                continue
            kind = t[0][0]
            texts = [x for x in t[1:] if x[1]]
            if not texts or (kind == "string" and False):
                continue
            text = texts[-1][0]
            if not any(ord(c) > 127 for c in text):
                continue
            avail = None
            if kind == "button":
                ind = len(raw) - len(raw.lstrip("\t"))
                for k in range(i + 1, min(i + 8, len(lines))):
                    r2 = lines[k]
                    if r2.strip() and len(r2) - len(r2.lstrip("\t")) <= ind:
                        break
                    m = re.match(r"\s*dimensions\s+([\d.]+)", r2)
                    if m:
                        avail = float(m.group(1)) - 10
                        break
            c = clean_label(text)
            px = est_px(c)
            rows.append((px / avail if avail else 0, px, len(c), kind, c, f"{f.name if 'compact' not in str(f) else 'compact_layout/interfaces.txt'}:{i+1}", avail))
    rows.sort(key=lambda r: (-(r[0] > 1.0), -r[1]))
    names = []
    for p in sorted(ZH_UI.glob("display name*.txt")):
        for no, ind, s in code_lines(read(p)):
            t = tokenize(s)
            if ind >= 1 and t and t[0][1]:
                names.append((est_px(t[0][0]), len(t[0][0]), t[0][0], f"{p.name}:{no}"))
    names.sort(reverse=True)
    over = [r for r in rows if r[0] > 1.0]
    src_count = Counter(r[5].split(':')[0] for r in rows)
    report.append("- 各界面文件扫描条目: " + ", ".join(f"{k}={v}" for k, v in src_count.items()))
    long_names = []
    for nm in ("display names ships.txt", "display names outfits.txt", "display names planets.txt"):
        p = ZH_UI / nm
        for no, ind, s in code_lines(read(p)):
            t = tokenize(s)
            if ind >= 1 and t and t[0][1]:
                h = sum(1 for c in t[0][0] if 0x4E00 <= ord(c) <= 0x9FFF)
                if h > 12:
                    long_names.append((h, t[0][0], f"{p.name}:{no}"))
    long_names.sort(reverse=True)
    LONG.extend(long_names)
    report.append(f"- 飞船/装备/行星 display names 汉字数>12 的条目: {len(long_names)}")
    report.append("\n### >12 汉字 Top 20（飞船/装备/行星）\n")
    report.append("| # | 文本 | 汉字数 | 位置 |\n|---|---|---|---|")
    for n, r in enumerate(long_names[:20], 1):
        report.append(f"| {n} | {r[1]} | {r[0]} | {r[2]} |")
    report.append("")
    report.append("## 4. 移动端 UI 文本超宽预警\n")
    report.append(f"- UI 文本条目: {len(rows)}；按钮估算超出自身 dimensions 的: {len(over)}；display names 条目: {len(names)}（估算宽度按 14px 字体，汉字 14px、ASCII 7px）\n")
    report.append("### Top 30 UI 文本（超宽按钮优先，其后按估算像素宽度）\n")
    report.append("| # | 类型 | 文本 | 字符数 | 估宽px | 可用px | 位置 |\n|---|---|---|---|---|---|---|")
    for n, r in enumerate(rows[:30], 1):
        report.append(f"| {n} | {r[3]} | {r[4]} | {r[2]} | {r[1]:.0f} | {r[6] if r[6] else '-'} | {r[5]} |")
    report.append("\n### Top 30 display names 最长条目\n")
    report.append("| # | 文本 | 字符数 | 估宽px | 位置 |\n|---|---|---|---|---|")
    for n, r in enumerate(names[:30], 1):
        report.append(f"| {n} | {r[2]} | {r[1]} | {r[0]:.0f} | {r[3]} |")
    report.append("")
    return len(rows), len(over), rows[:3], names[:3]


# ---------------------------------------------------------------- check 5
def check_credits(report, max_halfwidth=36):
    credits_path = ROOT / "credits.txt"
    over = []
    for no, line in enumerate(read(credits_path).split("\n"), 1):
        w = sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in line)
        if w > max_halfwidth:
            over.append((no, w, line))
    report.append("## 5. 主菜单 credits.txt 行宽门禁\n")
    report.append(f"- 阈值: <= {max_halfwidth} 半角宽（约 {max_halfwidth // 2} 全角汉字）；超限行数: {len(over)}\n")
    for no, w, line in over[:20]:
        report.append(f"- `credits.txt:{no}` (w={w}): `{line}`")
    report.append("")
    return len(over), over


# ---------------------------------------------------------------- check 6
def check_intel_guides(report):
    guides_path = ZH_UI / "intel_guides.txt"
    if not guides_path.exists():
        report.append("## 6. 深空情报站条件键与星系校验\n- 缺失 `intel_guides.txt`\n")
        return 1, ["missing intel_guides.txt"]
    all_data = "\n".join(read(p) for p in sorted(DATA.rglob("*.txt")) if p.is_file())
    player_cpp = read(ROOT / "source/PlayerInfo.cpp")
    issues = []
    checked = 0
    for no, _, s in code_lines(read(guides_path)):
        toks = tokenize(s)
        if len(toks) < 2:
            continue
        k, v = toks[0][0], toks[1][0]
        if k == "system":
            checked += 1
            if f'system "{v}"' not in all_data and f"system {v}" not in all_data:
                issues.append(f"intel_guides.txt:{no} unknown system: {v!r}")
        elif k in ("unlock", "progress"):
            checked += 1
            if v.startswith("visited system: ") or v.startswith("visited planet: "):
                prefix = v.split(": ", 1)[0] + ": "
                if f'conditions["{prefix}"]' not in player_cpp:
                    issues.append(f"intel_guides.txt:{no} unknown prefix {prefix!r}")
                continue
            if v in all_data:
                continue
            parts = v.rsplit(": ", 1)
            if len(parts) == 2 and parts[1] in ("offered", "done", "active", "failed", "declined"):
                if f'mission "{parts[0]}"' in all_data:
                    continue
            issues.append(f"intel_guides.txt:{no} unresolved {k} condition: {v!r}")
    report.append("## 6. 深空情报站条件键与星系校验\n")
    report.append(f"- 校验条目数: {checked}；未命中异常: {len(issues)}\n")
    for iss in issues:
        report.append(f"- {iss}")
    report.append("")
    return len(issues), issues


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261217)
    ap.add_argument("--samples", type=int, default=120)
    a = ap.parse_args()
    STATE.mkdir(exist_ok=True)
    rep = ["# 静态质检报告 (qa_static_check.py)\n"]
    r1 = check_tags(rep)
    r2 = check_fonts(rep)
    r3 = check_phrases(rep, a.seed, a.samples)
    r4 = check_width(rep)
    r5 = check_credits(rep)
    r6 = check_intel_guides(rep)
    (STATE / "qa_static_report.md").write_text("\n".join(rep), encoding="utf-8")
    print(f"[1] tags: pairs={r1[0]} files_with_diff={r1[1]} missing={r1[2]} extra={r1[3]}")
    print(f"[2] fonts: unique_nonascii={r2[0]} unique_cjk={r2[1]} uncovered={r2[2]}")
    print(f"[3] phrases: parsed={r3[0]} samples={r3[1]} unresolved_refs={r3[2]}")
    print(f"[4] width: ui_entries={r4[0]} buttons_over_dims={r4[1]}")
    for r in r4[2]:
        print(f"    ui top: {r[4]} ({r[2]} chars, ~{r[1]:.0f}px, {r[5]})")
    for r in r4[3]:
        print(f"    name top: {r[2]} ({r[1]} chars, {r[3]})")
    pa = PHRASE_ANOM
    print(f"[3+] phrase anomalies: spaced={len(pa['spaced'])} english={len(pa['english'])} empty={len(pa['empty'])} replace_en={len(pa['rep_en'])}/{pa['replaces']}")
    print(f"[4+] display names >12 hanzi: {len(LONG)}; top: {[(x[1], x[2]) for x in LONG[:3]]}")
    print(f"[5] credits: over_max_width={r5[0]}")
    print(f"[6] intel_guides: unresolved={r6[0]}")
    for iss in r6[1]:
        print(f"    - {iss}")
    return 1 if (r1[1] or r2[2] or r5[0] or r6[0]) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())


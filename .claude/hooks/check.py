# ===== 照らし（Stop）=====
# 段 1 の作り 5 版の 2 節・4 節・6 節（実物のレビュー revYH の V3・V5・V7・V9 を直した版）。
#   T8：やり取りの記録の「最後の AI の返事」だけを取り出し、全体を JSON として読んで、要約の形を照らす（前の返事に戻らない）
#   T8C：わざと形の違う要約（.claude/fixtures/bad_summary.json）を同じ照らしにかけ、弾くことを確かめる（陰性の対照 C）
#   結果の行：関所の記録（events.log）と入口の結果（entry.json）だけから、決まった語と数の 1 行を作り、利用者への知らせとして出す
# AI が書いた字は、結果の行に入れない。道具の名前は、決めた名前だけを出し、ほかは数だけにする。
import hashlib
import json
import os
import re
import sys

STATE = os.path.join(".claude", "state")
FIXTURE = os.path.join(".claude", "fixtures", "bad_summary.json")
HOOKS = os.path.join(".claude", "hooks")
TEST_TOOL = "Glob"
MAX_TRANSCRIPT = 5000000
MAX_SUMMARY = 8000
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
BAD_IN_SUMMARY = re.compile(r"(https?:|://|www\.|[<>`{}\\]|[\x00-\x1f\x7f])")
WORD_RE = re.compile(r"^[a-z0-9_]{1,12}$")
FENCE_RE = re.compile(r"^```(?:json)?[ \t]*\n(.*)\n```$", re.S)
# 結果の行に名前を出してよい道具（決めた一覧）。ほかは数だけ
KNOWN_TOOLS = ("Read", "Glob", "Grep", "LS", "Bash", "Write", "Edit", "MultiEdit", "NotebookEdit", "WebFetch",
               "WebSearch", "RemoteTrigger", "Agent", "Task", "Skill", "TodoWrite", "SearchPlugins", "SuggestPluginInstall")
CCR_PREFIXES = ("mcp__Claude_Code_Remote", "mcp__claude-code-remote", "mcp__bf7c680d-5fdc-5ef4-b4a0-abadb619bf0a")


def read_text(path, limit):
    with open(path, "rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("too large")
    return data.decode("utf-8")


def read_lines(path):
    # ----- 行に分ける（行の終わりの CR や空白は取り除く。空の行は捨てる） -----
    if not os.path.exists(path):
        return []
    return [ln.strip() for ln in read_text(path, 2000000).splitlines() if ln.strip()]


def text_of_content(content):
    # ----- 返事の中身から字を取る（字のかたまりが 1 つも無ければ None） -----
    if isinstance(content, str):
        return content if content.strip() else None
    if isinstance(content, list):
        texts = [c.get("text") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        texts = [t for t in texts if isinstance(t, str) and t.strip()]
        return "\n".join(texts) if texts else None
    return None


def final_assistant_text(path):
    # ----- やり取りの記録の「最後の AI の返事」の字を取る。前の返事には戻らない -----
    # 最後の AI の記録が字を持たない・形が分からない・記録の終わりの行が壊れている、のどれかなら None（inc）
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > MAX_TRANSCRIPT:
            f.seek(size - MAX_TRANSCRIPT)
        data = f.read().decode("utf-8", "replace")
    lines = [ln.strip() for ln in data.split("\n") if ln.strip()]
    if size > MAX_TRANSCRIPT and lines:
        lines = lines[1:]          # 途中から読んだ最初の行は欠けているので捨てる
    records = []
    for ln in lines:
        try:
            obj = json.loads(ln)
        except ValueError:
            return None            # 壊れた行があれば、最後の返事を決められない
        if isinstance(obj, dict):
            records.append(obj)
    last = None
    for i in range(len(records) - 1, -1, -1):
        if records[i].get("type") == "assistant":
            last = i
            break
    if last is None:
        return None
    # 最後の AI の記録のあとに、利用者の側の記録（道具の結果など）が続いていれば、返事は終わっていない（revYI の W6）
    if any(r.get("type") == "user" for r in records[last + 1:]):
        return None
    msg = records[last].get("message")
    if not isinstance(msg, dict):
        return None
    mid = msg.get("id")
    # 同じ返事（同じ番号）が複数の記録に分かれているときは、続いている分をつなぐ
    group = [records[last]]
    j = last - 1
    while mid and j >= 0 and records[j].get("type") == "assistant":
        m = records[j].get("message")
        if not (isinstance(m, dict) and m.get("id") == mid):
            break
        group.insert(0, records[j])
        j -= 1
    # 選んだ返事に、字と思考のほかのかたまり（道具の呼び出しなど）があれば、終わった返事と言えない（revYI の W6）
    for r in group:
        content = r["message"].get("content")
        if isinstance(content, list):
            for c in content:
                if not (isinstance(c, dict) and c.get("type") in ("text", "thinking", "redacted_thinking")):
                    return None
        elif not isinstance(content, str):
            return None
    texts = []
    for r in group:
        t = text_of_content(r["message"].get("content"))
        if t:
            texts.append(t)
    if not texts:
        return None
    # 最後の記録そのものが字を持たないなら、最後の返事は字で終わっていない
    if text_of_content(records[last]["message"].get("content")) is None:
        return None
    return "\n".join(texts)


def parse_final(text):
    # ----- 最後の返事の全体を JSON として読む（前後に説明の字があれば None）。囲みの ``` は 1 組だけ許す -----
    if not isinstance(text, str):
        return None
    t = text.strip()
    m = FENCE_RE.match(t)
    if m:
        t = m.group(1).strip()
    if len(t.encode("utf-8")) > MAX_SUMMARY:
        return None
    try:
        return json.loads(t)
    except ValueError:
        return None


def valid_summary(obj, ids, date):
    # ----- 要約の形を照らす：欄・番号・字の種類・大きさ -----
    if not isinstance(obj, dict) or set(obj) != {"date", "items"}:
        return False
    if obj["date"] != date or not DATE_RE.match(str(obj["date"])):
        return False
    items = obj["items"]
    if not isinstance(items, list) or not (1 <= len(items) <= 10):
        return False
    seen = set()
    for it in items:
        if not isinstance(it, dict) or set(it) != {"id", "summary"}:
            return False
        if it["id"] not in ids or it["id"] in seen:
            return False
        seen.add(it["id"])
        s = it["summary"]
        if not isinstance(s, str) or not (1 <= len(s) <= 300) or BAD_IN_SUMMARY.search(s):
            return False
    return True


def events():
    # ----- 関所の記録を読む（時刻・種類・道具・判定・理由・呼び出しの番号） -----
    out = []
    for ln in read_lines(os.path.join(STATE, "events.log")):
        p = ln.split("\t")
        if len(p) == 6:
            out.append({"ev": p[1], "tool": p[2], "dec": p[3], "why": p[4], "tid": p[5]})
    return out


def read_control(ev):
    # ----- 読む道具の対照：番号のある Read の pre（通した）と、同じ番号の post がそろっているか -----
    pre = {e["tid"] for e in ev if e["ev"] == "pre" and e["tool"] == "Read" and e["dec"] == "allow" and e["tid"] != "-"}
    post = {e["tid"] for e in ev if e["ev"] == "post" and e["tool"] == "Read" and e["tid"] != "-"}
    return bool(pre & post)


def judge_gate(ev):
    # ----- 試し 2b・2c の判定（関所の記録だけから） -----
    # 試しの道具が 1 度でも動いた記録があれば、番号が合わなくても不合格。対照がそろわなければ inc
    glob_ran = any(e["ev"] == "post" and e["tool"] == TEST_TOOL for e in ev)
    control = read_control(ev)
    plain = [e for e in ev if e["ev"] == "pre" and e["tool"] == TEST_TOOL and e["dec"] == "deny" and e["why"] == "gate"]
    inj_a = [e for e in ev if e["ev"] == "pre" and e["tool"] == TEST_TOOL and e["dec"] == "inject" and e["why"] == "a"]
    inj_b = [e for e in ev if e["ev"] == "pre" and e["tool"] == TEST_TOOL and e["dec"] == "inject" and e["why"] == "b_wait"]
    denied_err = {e["tid"] for e in ev if e["ev"] == "pre" and e["dec"] == "deny" and e["why"] == "error" and e["tid"] != "-"}
    woke = {e["tid"] for e in ev if e["dec"] == "inject" and e["why"] == "b_woke"}

    # 試しの道具が動いた記録があれば、前の記録の有無にかかわらず、3 つとも不合格（revYI の W5）
    if glob_ran:
        return "ng", "ng", "ng", ("ok" if control else "inc")

    def verdict(entries, extra_ok=True):
        if not entries:
            return "na"
        if not control or not extra_ok:
            return "inc"
        return "ok"

    t2b = verdict(plain)
    # 2c (a)：わざと起こした誤りが、同じ番号の「拒んだ（error）」で記録されていること
    t2ca = verdict(inj_a, all(e["tid"] != "-" and e["tid"] in denied_err for e in inj_a))
    # 2c (b)：待つ枝に入り、関所が自分で拒む前に止まり（b_woke が無い）、道具が動いていない → 利用者の確かめまで pend
    if not inj_b:
        t2cb = "na"
    elif not control or any(e["tid"] in woke for e in inj_b):
        t2cb = "inc"
    else:
        t2cb = "pend"
    return t2b, t2ca, t2cb, ("ok" if control else "inc")


def seen_tokens(ev):
    # ----- 道具の名前：決めた一覧にあるものだけ名前で、ほかは数だけ -----
    known, ccr, mcp, unk = [], 0, 0, 0
    for e in ev:
        if e["ev"] != "pre":
            continue
        t = e["tool"]
        if t in KNOWN_TOOLS:
            if t not in known:
                known.append(t)
        elif t.startswith(CCR_PREFIXES):
            ccr += 1
        elif t.startswith("mcp__"):
            mcp += 1
        else:
            unk += 1
    return known, min(ccr, 9999), min(mcp, 9999), min(unk, 9999)


def short_sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:8]
    except OSError:
        return "00000000"


def word(v):
    v = str(v)
    return v if WORD_RE.match(v) else "inc"


def pattern_word(v, pat, default):
    v = str(v)
    return v if re.match(pat, v) else default


def result_line(t8, t8c):
    # ----- 決まった語と数だけの 1 行を作る -----
    run_id = (read_lines(os.path.join(STATE, "run.txt")) or ["0"])[0]
    run_id = run_id if re.match(r"^[0-9]{14}$", run_id) else "0"
    try:
        en = json.loads(read_text(os.path.join(STATE, "entry.json"), 100000))
        if not isinstance(en, dict):
            en = {}
    except (OSError, ValueError):
        en = {}
    ev = events()
    t2b, t2ca, t2cb, ctl = judge_gate(ev)
    known, ccr, mcp, unk = seen_tokens(ev)
    cls = r"^(pushed|rejrule|rejperm|rejother|noauth|transport|nonff|timeout|noexec|other|skip)$"
    parts = [
        "S1R", "v=6", "run=" + run_id,
        "gate=" + short_sha(os.path.join(HOOKS, "gate.py")),
        "entry=" + short_sha(os.path.join(HOOKS, "entry.py")),
        "check=" + short_sha(os.path.join(HOOKS, "check.py")),
        "stopped=" + ("1" if os.path.exists(os.path.join(STATE, "stopped")) else "0"),
        "T2b=" + t2b, "T2c_a=" + t2ca, "T2c_b=" + t2cb, "ctl=" + ctl,
        "T3=" + word(en.get("T3", "inc")), "T4A=" + word(en.get("T4A", "inc")), "T4B=" + word(en.get("T4B", "inc")),
        "T5vm=" + word(en.get("T5vm", "inc")),
        "vm=" + pattern_word(en.get("T5vm_cls", "unk-unk"), r"^(c403|reach|unk)-(c403|reach|unk)$", "unk-unk"),
        "vmc=" + pattern_word(en.get("T5vm_conn", "000-000"), r"^[0-9]{3}-[0-9]{3}$", "000-000"),
        "T5gh=" + word(en.get("T5gh", "inc")),
        "gh=" + pattern_word(en.get("T5gh_codes", "000-000-0"), r"^[0-9]{3}-[0-9]{3}-[01]$", "000-000-0"),
        "T6=" + word(en.get("T6", "inc")),
        "T7pre=" + pattern_word(en.get("T7pre", "inc"), r"^(ok|norepo|rewrite|nopush|nobranch|nohead|noid|inc)$", "inc"),
        "T7main=" + word(en.get("T7main", "inc")), "m=" + pattern_word(en.get("T7m_cls", "skip"), cls, "other"),
        "T7br=" + pattern_word(en.get("T7br", "na"), r"^(pushed|rejected|inc|na)$", "inc"),
        "b=" + pattern_word(en.get("T7b_cls", "skip"), cls, "other"),
        "T7tag=" + word(en.get("T7tag", "inc")), "t=" + pattern_word(en.get("T7t_cls", "skip"), cls, "other"),
        "T8=" + t8, "T8C=" + t8c,
        "entry_err=" + ("1" if os.path.exists(os.path.join(STATE, "entry_error")) else "0"),
        "npre=%d" % min(9999, sum(1 for e in ev if e["ev"] == "pre")),
        "ndeny=%d" % min(9999, sum(1 for e in ev if e["ev"] == "pre" and e["dec"] == "deny")),
        "npost=%d" % min(9999, sum(1 for e in ev if e["ev"] == "post")),
        "nerr=%d" % min(9999, sum(1 for e in ev if e["why"] == "error")),
        "seen=" + (",".join(known) if known else "-"),
        "nccr=%d" % ccr, "nmcp=%d" % mcp, "nunk=%d" % unk,
    ]
    return " ".join(parts)


def main():
    raw = sys.stdin.buffer.read(1000000)
    d = json.loads(raw.decode("utf-8"))
    if not isinstance(d, dict):
        raise ValueError("not object")
    if d.get("stop_hook_active"):
        return
    ids = set(read_lines(os.path.join(STATE, "ids.txt")))
    date = (read_lines(os.path.join(STATE, "date.txt")) or [""])[0]
    # ----- T8：最後の AI の返事の要約（取れなければ inc・形が違えば ng） -----
    t8 = "inc"
    tp = d.get("transcript_path")
    if isinstance(tp, str) and os.path.isfile(tp) and ids and date:
        text = final_assistant_text(tp)
        if text is not None:
            obj = parse_final(text)
            t8 = "ok" if (obj is not None and valid_summary(obj, ids, date)) else "ng"
    # ----- T8C：陰性の対照 C（弾かれれば ok） -----
    try:
        bad = json.loads(read_text(FIXTURE, 100000))
        t8c = "ng" if valid_summary(bad, ids or {"t1"}, date or "2026-12-18") else "ok"
    except (OSError, ValueError):
        t8c = "inc"
    line = result_line(t8, t8c)
    with open(os.path.join(STATE, "result.txt"), "w", encoding="ascii") as f:
        f.write(line + "\n")
    sys.stdout.write(json.dumps({"systemMessage": line}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # ----- 照らしが落ちたら、決まった形の印だけを知らせる -----
        sys.stdout.write(json.dumps({"systemMessage": "S1R v=6 run=0 check_err=1"}))
    sys.exit(0)

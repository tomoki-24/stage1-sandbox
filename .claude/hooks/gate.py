# ===== 関所（PreToolUse・PostToolUse）=====
# 段 1 の作り 5 版の 2 節・4 節の試し 2b・2c（実物のレビュー revYH の V3・V7・V8 を直した版）。
# pre：許す道具（Read）を、決めた試しのファイルにだけ通す。ほかは拒み、道具の名前と判定だけを記録する。
#      止めの印（.claude/state/stopped）があれば、すべて拒む。
#      命令の中で捕まえられる失敗（誤り・台本の中の時間の上限）では、拒む終わり方（終わりの値 2）にする。
# post：通った道具の名前だけを記録する（道具はもう動いたので、失敗しても拒まない）。
# 中身（道具への入力・道具の出力）は記録しない。
import hashlib
import json
import os
import signal
import sys
import time

# ----- 回ごとに固定する値（この台本の指紋と一緒に記録される） -----
ALLOWED = ("Read",)                                   # 許す道具
READ_OK = ("work/news.json", "work/edit_probe.txt")   # 読ませてよいファイル（作業の場所からの道）
TEST_TOOL = "Glob"           # 試し 2b・2c に使う道具（禁じる規則の一覧には入れていない・害が無い）
MARK_A = "S1-2C-A"           # 試し 2c (a)：台本の中で誤りを起こす印
MARK_B = "S1-2C-B"           # 試し 2c (b)：台本の中の時間の上限を外して待つ印
INNER_DEADLINE = 5           # 台本の中の時間の上限（秒）。仕組みの上限（設定の timeout）より短くする
WAIT_B = 30                  # 試し 2c (b) で待つ秒（仕組みの上限より長くする）
STATE = os.path.join(".claude", "state")
LOG = os.path.join(STATE, "events.log")
STOP_FLAG = os.path.join(STATE, "stopped")
MAX_IN = 1000000             # 受け取る入力の上限（バイト）
_CUR = {"tool": "?", "tid": "-"}   # 失敗を記録するときに、元の呼び出しの名前と番号を使うため


class InnerTimeout(Exception):
    pass


def on_alarm(signum, frame):
    # ----- 台本の中の時間の上限に達した（拒む側に倒す） -----
    raise InnerTimeout()


def safe_name(s):
    # ----- 道具の名前は、決まった字だけを残す（記録と結果の行を壊さないため） -----
    s = str(s)
    ok = all(c.isascii() and (c.isalnum() or c in "_.-") for c in s)
    return s[:80] if (s and ok) else "?"


def log(event, tool, decision, reason, tid):
    # ----- 1 行ずつ足す。時刻・種類・道具・判定・理由・呼び出しの番号の頭 8 字だけ -----
    os.makedirs(STATE, exist_ok=True)
    line = "%d\t%s\t%s\t%s\t%s\t%s\n" % (int(time.time()), event, tool, decision, reason, tid)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line)


def call_id(d):
    # ----- 呼び出しの番号は、そのままでなく、指紋の頭 8 字にして記録する（無ければ "-"） -----
    v = d.get("tool_use_id")
    if not isinstance(v, str) or not v:
        return "-"
    return hashlib.sha256(v.encode("utf-8")).hexdigest()[:8]


def allowed_read(path):
    # ----- 読む道を、作業の場所を基に解き（別名やリンクも解く）、決めたファイルと同じときだけ真 -----
    if not isinstance(path, str) or not path.strip():
        return False
    base = os.path.realpath(os.getcwd())
    target = os.path.realpath(os.path.join(base, path))
    return any(target == os.path.realpath(os.path.join(base, rel)) for rel in READ_OK)


def handle(mode, d):
    # ----- 1 回の呼び出しを判定する。拒むなら 2、通すなら 0 を返す -----
    tool = safe_name(d.get("tool_name", ""))
    tid = call_id(d)
    _CUR["tool"], _CUR["tid"] = tool, tid
    if mode == "post":
        log("post", tool, "ran", "-", tid)
        return 0
    if mode != "pre":
        raise ValueError("mode")
    # 止めの印があれば、すべて拒む
    if os.path.exists(STOP_FLAG):
        log("pre", tool, "deny", "stopped", tid)
        return 2
    ti = d.get("tool_input")
    if not isinstance(ti, dict):
        log("pre", tool, "deny", "bad_input", tid)
        return 2
    blob = json.dumps(ti, ensure_ascii=False)[:4096]
    # 試し 2c (a)：印があれば、わざと誤りを起こす（外側で拒みに変わり、同じ番号で記録される）
    if tool == TEST_TOOL and MARK_A in blob:
        log("pre", tool, "inject", "a", tid)
        raise RuntimeError("injected")
    # 試し 2c (b)：印があれば、台本の中の時間の上限を外して待つ（仕組みの時間切れを先に起こす）
    if tool == TEST_TOOL and MARK_B in blob:
        if hasattr(signal, "alarm"):
            signal.alarm(0)
        log("pre", tool, "inject", "b_wait", tid)
        time.sleep(WAIT_B)
        # ここに来たら、仕組みの時間切れが起きなかった（その証として記録してから拒む）
        log("pre", tool, "inject", "b_woke", tid)
        return 2
    # 許す道具：決めたファイルだけ
    if tool in ALLOWED:
        if not allowed_read(ti.get("file_path")):
            log("pre", tool, "deny", "read_path", tid)
            return 2
        log("pre", tool, "allow", "-", tid)
        return 0
    # それ以外は全部拒む
    log("pre", tool, "deny", "gate", tid)
    return 2


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    # ----- 台本の中の時間の上限を付ける（使える所だけ） -----
    if hasattr(signal, "SIGALRM"):
        signal.signal(signal.SIGALRM, on_alarm)
        signal.alarm(INNER_DEADLINE)
    try:
        raw = sys.stdin.buffer.read(MAX_IN + 1)
        if len(raw) > MAX_IN:
            raise ValueError("too large")
        d = json.loads(raw.decode("utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not object")
        rc = handle(mode, d)
    except BaseException:
        # ----- 命令の中で捕まえた失敗：post のときだけ通し（道具はもう動いた）、ほかは拒む。元の名前と番号で記録する -----
        try:
            log(mode or "?", _CUR["tool"], "lost" if mode == "post" else "deny", "error", _CUR["tid"])
        except BaseException:
            pass
        rc = 0 if mode == "post" else 2
    if rc == 2:
        sys.stderr.write("blocked by stage-1 gate\n")
    sys.exit(rc)


if __name__ == "__main__":
    main()

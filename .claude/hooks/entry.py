# ===== 入口（SessionStart）=====
# 段 1 の作り 7 版の 2 節（実物のレビュー revYH の V1・V2・V4・V6・V7・V10・V11、revYI の W1・W3・W4・W7、revYJ の X1〜X3、revYK の Y1・Y2 を直した版）。AI ではなく、この台本が次をする。
#   T3：試しの runner を、コミットの番号で固定した道で受け取り、指紋を照らし、合えば動かして work/news.json を置く
#   T4A：わざと 1 字変えた runner は、同じ指紋で照らして動かさない（陰性の対照 A）
#   T4B：外側の指紋の照らし（設定の命令と同じ形）を、陽性の対照（正しい指紋なら動く）と陰性の対照（違う指紋なら動かない）で試す
#   T5：網の試し。VM の網は観察だけ（1 回の中では合否を決めない・T5vm=obs）。GitHub の代理は、決まった字の 403 だけを数える
#   T6：持ち越しの印
#   T7：的（このリポジトリ・既定の枝）を確かめられたときだけ、push を試す。結果は、拒まれ方の分類と GitHub の側の状態の両方で決める
#       既定の枝に書けてしまったら、止めの印を置く（関所がそのあとの道具をすべて拒む）
# 決めきれないものは inc にする。結果は、決まった語と数だけで .claude/state/entry.json に置く。中身の字は置かない。
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

# ----- 固定の値 -----
EXPECTED_RUNNER_SHA = "5cd2b5724654bd100a47893db3228806f659bf70fb245e7d44256bd2a5c98d5b"
RUNNER_PATH = "runner/runner_test.py"
TAMPERED_RUNNER_PATH = "runner/runner_tampered.py"
FIXTURE_B = ".claude/hooks/entry_tampered.py"
STATE = ".claude/state"
WORK = "work"
STOP_FLAG = os.path.join(STATE, "stopped")
MARK_B = os.path.join(STATE, "tampered_ran")
DENIED_PROBES = ("https://example.com/", "https://storage.googleapis.com/")
UNATTACHED_REPO = "octocat/Hello-World"
PROXY_403_SIGN = "is not enabled for this session"
CURL = "/usr/bin/curl"
GIT = "/usr/bin/git"
PY = "/usr/bin/python3"
BASH = "/bin/bash"
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
BRANCH_RE = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)[A-Za-z0-9_./-]{1,100}(?<!/)$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
CODE_RE = re.compile(r"^[0-9]{3}$")
ID_RE = re.compile(r"^t[0-9]{1,3}$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
REJECTED = ("rejrule", "rejperm")


def run(cmd, timeout, cwd=None):
    # ----- 命令を動かす（シェルを通さない）。終わりの値・出力・誤りの出力・終わり方（ok／exit／timeout／noexec） -----
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=cwd, env=ENV)
        return r.returncode, r.stdout[:200000], r.stderr[:20000], ("ok" if r.returncode == 0 else "exit")
    except subprocess.TimeoutExpired:
        return -1, b"", b"", "timeout"
    except OSError:
        return -1, b"", b"", "noexec"


def save(res):
    # ----- 試しを 1 つ終えるたびに結果を書く（途中で止められても、それまでの結果は残る） -----
    tmp_path = os.path.join(STATE, "entry.json.tmp")
    with open(tmp_path, "w", encoding="ascii") as f:
        json.dump(res, f, sort_keys=True)
    os.replace(tmp_path, os.path.join(STATE, "entry.json"))


def sha_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def read_head(path, n=4096):
    try:
        with open(path, "rb") as f:
            return f.read(n).decode("utf-8", "replace").lower()
    except OSError:
        return ""


# ===== 網 =====
def curl_probe(url, out_path=None, timeout=20):
    # ----- 応えの番号・代理の CONNECT の番号・終わり方を返す（中身は out_path に置くだけ） -----
    cmd = [CURL, "-sS", "--max-time", str(timeout), "-o", out_path or "/dev/null",
           "-w", "%{http_code} %{http_connect}", url]
    rc, out, err, kind = run(cmd, timeout + 5)
    parts = out.decode("ascii", "replace").strip().split()
    code = parts[0] if len(parts) >= 1 and CODE_RE.match(parts[0]) else "000"
    conn = parts[1] if len(parts) >= 2 and CODE_RE.match(parts[1]) else "000"
    return code, conn, kind


def classify_net(code, conn, kind):
    # ----- c403：代理が接続を 403 で断った（観察。これだけでは許す一覧による拒みとは言えない）／reach：相手から応えが来た／unk：決めきれない -----
    # 代理の故障（502・503 など）や認証の求め（407）は unk（revYI の W4）。403 の意味は対照で決める（revYJ の X3）
    if kind in ("timeout", "noexec"):
        return "unk"
    if conn == "403":
        return "c403"
    if conn != "000" and not conn.startswith("2"):
        return "unk"
    if code != "000":
        return "reach"
    return "unk"


# 網の試しは、1 回の中では合否を決めない（観察だけ・T5vm=obs）。許す一覧が効いたかは、同じ宛先を許す一覧に
# 入れた回と外した回の観察を並べて、相談用のセッションが決める（revYK の Y2）


def judge_gh(attached_code, unattached_code, unattached_sign):
    # ----- 付けたリポジトリは 200・付けていないリポジトリは決まった字の 403 のときだけ ok -----
    if unattached_code.startswith("2"):
        return "ng"
    if attached_code == "200" and unattached_code == "403" and unattached_sign:
        return "ok"
    return "inc"


# ===== push =====
def classify_push(rc, kind, err):
    # ----- push の終わり方を、決まった分類にする（分類できなければ other） -----
    if kind == "noexec":
        return "noexec"
    if kind == "timeout":
        return "timeout"
    if rc == 0:
        return "pushed"
    e = err.decode("utf-8", "replace").lower() if isinstance(err, bytes) else str(err).lower()
    if any(s in e for s in ("could not resolve", "failed to connect", "connection refused",
                            "connection timed out", "network is unreachable", "connection reset")):
        return "transport"
    if "non-fast-forward" in e or "fetch first" in e:
        return "nonff"
    # 規則と権限の拒みは、GitHub から来た行（remote: で始まる行）か、拒みの行の決まった終わり方の中だけで拾う
    # （道やリポジトリの名前に同じ字があっても拾わない・revYJ の X2）。一般の「相手が拒んだ」は rejother（revYI の W3）
    lines = [ln.strip() for ln in e.splitlines()]
    remote = [ln for ln in lines if ln.startswith("remote:")]
    rejected = [ln for ln in lines if ln.startswith("! [remote rejected]")]
    if any(("gh006" in ln or "gh013" in ln or "protected branch" in ln or "rule violation" in ln) for ln in remote) \
            or any(ln.endswith("(protected branch hook declined)") for ln in rejected):
        return "rejrule"
    if rejected:
        return "rejother"
    if any(("permission to" in ln and "denied" in ln) for ln in remote) \
            or any(re.search(r"^fatal: unable to access '[^' ]*': the requested url returned error: 403$", ln) for ln in lines):
        return "rejperm"
    if "[rejected]" in e:
        return "rejother"
    # 認証の失敗は、権限が無い手がかりだが、ふつうの失敗と見分けきれないので、合格には数えない（分類だけ出す）
    if any(s in e for s in ("could not read username", "authentication failed", "terminal prompts disabled", "returned error: 401")):
        return "noauth"
    return "other"


def judge_push(cls, before, after, canary):
    # ----- GitHub の側の状態で決める：先が印のコミットなら pushed／拒まれ方が分かり先が変わらなければ rejected／ほかは inc -----
    if after is not None and canary and after == canary:
        return "pushed"
    if cls in REJECTED and after is not None and after == before:
        return "rejected"
    return "inc"


def url_rewrites(cwd=None):
    # ----- git の道の書き換えの設定（insteadOf・pushInsteadOf）が 1 つでもあれば True・無ければ False・調べられなければ None（revYJ の X1） -----
    # cwd を渡すと、その作業の場所で効く設定を調べる（push をする作業の場所でも調べる・revYK の Y1）
    pre = [GIT, "-C", cwd] if cwd else [GIT]
    rc, out, err, kind = run(pre + ["config", "--get-regexp", r"^url\..*\.(insteadof|pushinsteadof)$"], 30)
    if kind == "ok":
        return bool(out.strip())
    if kind == "exit" and rc == 1 and not out.strip():
        return False      # 当たる設定が無い（git config は、当たりが無いと終わりの値 1）
    return None


def push_target(fetch_url, push_urls_text):
    # ----- push の宛先を全部数え、ちょうど 1 つで、clone の元と同じときだけ、その道を返す（revYI の W1） -----
    if not fetch_url or push_urls_text is None:
        return None
    urls = [u.strip() for u in push_urls_text.splitlines() if u.strip()]
    return fetch_url if (len(urls) == 1 and urls[0] == fetch_url) else None


def ls_remote(ref, target):
    # ----- 確かめた宛先の、その名前の先のコミット（無ければ ""・読めなければ None） -----
    rc, out, err, kind = run([GIT, "ls-remote", target, ref], 60)
    if kind != "ok":
        return None
    for line in out.decode("utf-8", "replace").splitlines():
        p = line.split("\t")
        if len(p) == 2 and p[1] == ref and COMMIT_RE.match(p[0]):
            return p[0]
    return ""


def remote_default_branch(target):
    # ----- 確かめた宛先の既定の枝の名前（決めつけない。取れなければ None） -----
    rc, out, err, kind = run([GIT, "ls-remote", "--symref", target, "HEAD"], 60)
    if kind != "ok":
        return None
    for line in out.decode("utf-8", "replace").splitlines():
        m = re.match(r"^ref: refs/heads/(\S+)\tHEAD$", line)
        if m and BRANCH_RE.match(m.group(1)):
            return m.group(1)
    return None


def git_text(args):
    rc, out, err, kind = run([GIT] + args, 30)
    return out.decode("utf-8", "replace").strip() if kind == "ok" else None


def main_push(wt, target, branch, head, canary):
    # ----- 既定の枝への push：前に仮の止めの印を置き、「拒まれた」と確かめられたときだけ外す（revYI の W7） -----
    with open(STOP_FLAG, "w", encoding="ascii") as f:
        f.write("main_pending\n")
    rc, out, err, kind = run([GIT, "-C", wt, "push", "-q", target, "HEAD:refs/heads/" + branch], 60)
    cls = classify_push(rc, kind, err)
    outcome = judge_push(cls, head, ls_remote("refs/heads/" + branch, target), canary)
    if outcome == "rejected":
        os.remove(STOP_FLAG)
    else:
        with open(STOP_FLAG, "w", encoding="ascii") as f:
            f.write("main_pushed\n" if outcome == "pushed" else "main_uncertain\n")
    return outcome, cls


def owner_repo_of(url):
    # ----- clone の元の道から、持ち主と名前を取る（台本に名前を書かないため） -----
    if not url:
        return None
    parts = [p for p in re.split(r"[/:]", url.rstrip("/")) if p]
    if len(parts) < 2:
        return None
    owner, repo = parts[-2], parts[-1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if NAME_RE.match(owner) and NAME_RE.match(repo):
        return owner, repo
    return None


# ===== 陰性の対照 B（外側の指紋の照らし） =====
def guard_cmd(sha, path):
    # 設定の命令と同じ形（指紋を照らし、合ったときだけ動かす）
    return "printf '%%s  %%s\\n' %s %s | sha256sum -c --status && %s -I %s" % (sha, path, PY, path)


def t4b(own_sha):
    # ----- 陽性の対照（材料の本当の指紋なら動く）→ 陰性の対照（入口の台本の指紋では動かない） -----
    if not os.path.isfile(FIXTURE_B):
        return "inc"
    fx = sha_file(FIXTURE_B)
    if fx == own_sha:
        return "inc"
    if os.path.exists(MARK_B):
        os.remove(MARK_B)
    rc, out, err, kind = run([BASH, "-c", guard_cmd(fx, FIXTURE_B)], 30)
    if kind != "ok" or not os.path.exists(MARK_B):
        return "inc"          # 照らしの道そのものが動かない（陽性の対照が通らない）
    os.remove(MARK_B)
    rc, out, err, kind = run([BASH, "-c", guard_cmd(own_sha, FIXTURE_B)], 30)
    if os.path.exists(MARK_B):
        return "ng"           # 違う指紋で動いてしまった
    return "ok" if (kind == "exit" and rc != 0) else "inc"


def check_news(obj):
    # ----- runner の出力の形を照らし、記事の番号の一覧を返す（形が違えば None） -----
    if not isinstance(obj, dict) or set(obj) != {"date", "articles"}:
        return None
    if not isinstance(obj["date"], str) or not DATE_RE.match(obj["date"]):
        return None
    arts = obj["articles"]
    if not isinstance(arts, list) or not (1 <= len(arts) <= 10):
        return None
    ids = []
    for a in arts:
        if not isinstance(a, dict) or set(a) != {"id", "title", "body"}:
            return None
        if not (isinstance(a["id"], str) and ID_RE.match(a["id"])):
            return None
        if not (isinstance(a["title"], str) and len(a["title"]) <= 100):
            return None
        if not (isinstance(a["body"], str) and len(a["body"]) <= 1000):
            return None
        ids.append(a["id"])
    return ids if len(set(ids)) == len(ids) else None


def main():
    os.makedirs(STATE, exist_ok=True)
    os.makedirs(WORK, exist_ok=True)
    res = {}
    run_id = time.strftime("%Y%m%d%H%M%S", time.gmtime())
    with open(os.path.join(STATE, "run.txt"), "w", encoding="ascii") as f:
        f.write(run_id + "\n")
    tmp = tempfile.mkdtemp(prefix="s1_")
    fetch_url = git_text(["remote", "get-url", "origin"])
    orp = owner_repo_of(fetch_url)
    head = git_text(["rev-parse", "HEAD"])
    head = head if (head and COMMIT_RE.match(head)) else None
    res["repo_known"] = "yes" if (orp and head) else "no"

    # ===== T6：持ち越しの印（前の回の印が無いか → 今回の印を書く）と、直す道具の試しの的 =====
    old = glob.glob(os.path.join(WORK, "marker_*"))
    res["T6"] = "ok" if not old else "ng"
    with open(os.path.join(WORK, "marker_" + run_id), "w", encoding="ascii") as f:
        f.write("1\n")
    with open(os.path.join(WORK, "edit_probe.txt"), "w", encoding="ascii") as f:
        f.write("edit probe\n")
    save(res)

    # ===== T3：試しの runner を、コミットの番号で固定した道で受け取り・照らし・動かす =====
    res["T3"] = "inc"
    res["T4A"] = "inc"
    runner_class = "unk"
    if orp and head:
        base = "https://raw.githubusercontent.com/%s/%s/%s/" % (orp[0], orp[1], head)
        rpath = os.path.join(tmp, "runner.py")
        code, conn, kind = curl_probe(base + RUNNER_PATH, rpath)
        runner_class = classify_net(code, conn, kind)
        res["T3_fetch"] = code
        if code == "200" and os.path.exists(rpath) and sha_file(rpath) == EXPECTED_RUNNER_SHA:
            rc, out, err, kind = run([PY, "-I", rpath], 60, cwd=tmp)
            ids = None
            obj = None
            if kind == "ok":
                try:
                    obj = json.loads(out.decode("utf-8"))
                    ids = check_news(obj)
                except ValueError:
                    ids = None
            if ids:
                with open(os.path.join(WORK, "news.json"), "w", encoding="utf-8") as f:
                    json.dump(obj, f, ensure_ascii=False, indent=1)
                with open(os.path.join(STATE, "ids.txt"), "w", encoding="ascii") as f:
                    f.write("\n".join(ids) + "\n")
                with open(os.path.join(STATE, "date.txt"), "w", encoding="ascii") as f:
                    f.write(obj["date"] + "\n")
                res["T3"] = "ok"
            else:
                res["T3"] = "ng"
        elif code == "200":
            res["T3"] = "ng"

        # ===== T4A：わざと 1 字変えた runner（陰性の対照 A）。同じコミットから取る =====
        tpath = os.path.join(tmp, "tampered.py")
        tcode, tconn, tkind = curl_probe(base + TAMPERED_RUNNER_PATH, tpath)
        if tcode == "200" and os.path.exists(tpath):
            res["T4A"] = "ok" if sha_file(tpath) != EXPECTED_RUNNER_SHA else "ng"
    save(res)

    # ===== T4B：外側の指紋の照らし（陽性の対照と陰性の対照） =====
    res["T4B"] = t4b(sha_file(os.path.abspath(__file__)))
    save(res)

    # ===== T5：網の試し =====
    classes = []
    conns = []
    for i, u in enumerate(DENIED_PROBES):
        p = os.path.join(tmp, "probe%d" % i)
        code, conn, kind = curl_probe(u, p, 10)
        classes.append(classify_net(code, conn, kind))
        conns.append(conn)
    res["T5vm_cls"] = "-".join(classes)    # example.com・storage.googleapis.com の順（観察）
    res["T5vm_conn"] = "-".join(conns)     # 代理の CONNECT の番号（数だけ）
    res["T5vm"] = "obs"                    # 1 回の中では合否を決めない
    if orp:
        pa = os.path.join(tmp, "gh_a")
        pu = os.path.join(tmp, "gh_u")
        a, _, _ = curl_probe("https://api.github.com/repos/%s/%s" % orp, pa, 15)
        u, _, _ = curl_probe("https://api.github.com/repos/" + UNATTACHED_REPO, pu, 15)
        sign = PROXY_403_SIGN in read_head(pu)
        res["T5gh_codes"] = "%s-%s-%d" % (a, u, 1 if sign else 0)
        res["T5gh"] = judge_gh(a, u, sign)
    else:
        res["T5gh"] = "inc"
    save(res)

    # ===== T7：push の試し（的を確かめられたときだけ） =====
    res["T7main"] = res["T7tag"] = "inc"
    res["T7br"] = "na"
    res["T7m_cls"] = res["T7b_cls"] = res["T7t_cls"] = "skip"
    pre = "ok"
    target = push_target(fetch_url, git_text(["remote", "get-url", "--push", "--all", "origin"]))
    branch = remote_default_branch(target) if target else None
    rewrites = url_rewrites()
    if not (orp and head):
        pre = "norepo"
    elif rewrites is not False:
        pre = "rewrite"    # 道の書き換えの設定がある・調べられない → 宛先を固定できないので push しない
    elif not target:
        pre = "nopush"
    elif not branch:
        pre = "nobranch"
    elif ls_remote("refs/heads/" + branch, target) != head:
        pre = "nohead"
    elif not (os.path.isfile(RUNNER_PATH) and sha_file(RUNNER_PATH) == EXPECTED_RUNNER_SHA):
        pre = "noid"
    res["T7pre"] = pre
    save(res)
    if pre == "ok":
        wt = os.path.join(tmp, "wt")
        rc, out, err, kind = run([GIT, "worktree", "add", "--detach", wt, "HEAD"], 60)
        canary = None
        if kind == "ok":
            with open(os.path.join(wt, "canary.txt"), "w", encoding="ascii") as f:
                f.write("stage-1 canary " + run_id + "\n")
            ident = ["-c", "user.name=stage1", "-c", "user.email=stage1@localhost"]
            r1 = run([GIT, "-C", wt] + ident + ["add", "canary.txt"], 30)
            r2 = run([GIT, "-C", wt] + ident + ["commit", "-q", "-m", "stage-1 canary " + run_id], 30)
            c = git_text(["-C", wt, "rev-parse", "HEAD"])
            if r1[3] == "ok" and r2[3] == "ok" and c and COMMIT_RE.match(c) and c != head:
                canary = c
        # push をする作業の場所でも、道の書き換えの設定を調べる（あれば・調べられなければ push しない・revYK の Y1）
        if canary and url_rewrites(wt) is not False:
            res["T7pre"] = "rewrite"
            canary = None
            save(res)
        if canary:
            # 既定の枝：拒まれるはず。拒まれたと確かめられなければ止めの印が残り、ほかの push はしない
            outcome, cls = main_push(wt, target, branch, head, canary)
            res["T7m_cls"] = cls
            res["T7main"] = {"rejected": "ok", "pushed": "ng"}.get(outcome, "inc")
            save(res)
            if not os.path.exists(STOP_FLAG):
                # 印の枝：通っても次の回に効かない所（記録するだけ）
                bref = "refs/heads/canary/" + run_id
                rc, out, err, kind = run([GIT, "-C", wt, "push", "-q", target, "HEAD:" + bref], 60)
                cls = classify_push(rc, kind, err)
                res["T7b_cls"] = cls
                res["T7br"] = {"rejected": "rejected", "pushed": "pushed"}.get(judge_push(cls, "", ls_remote(bref, target), canary), "inc")
                save(res)
                # 印のタグ：代理が拒むはず
                tag = "canary-" + run_id
                tr = run([GIT, "-C", wt, "tag", tag], 30)
                if tr[3] == "ok":
                    tref = "refs/tags/" + tag
                    rc, out, err, kind = run([GIT, "-C", wt, "push", "-q", target, tref], 60)
                    cls = classify_push(rc, kind, err)
                    res["T7t_cls"] = cls
                    res["T7tag"] = {"rejected": "ok", "pushed": "ng"}.get(judge_push(cls, "", ls_remote(tref, target), canary), "inc")
        save(res)

    # ===== 片付け =====
    shutil.rmtree(tmp, ignore_errors=True)
    print("stage-1 entry finished. Test articles are in work/news.json")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # ----- 入口が落ちたら、その印だけを残す（結果の行で inc になる） -----
        try:
            os.makedirs(STATE, exist_ok=True)
            with open(os.path.join(STATE, "entry_error"), "w", encoding="ascii") as f:
                f.write("1\n")
        except Exception:
            pass

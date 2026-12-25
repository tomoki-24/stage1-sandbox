# ===== 陰性の対照 B（外側の指紋の照らし）の材料 =====
# 本物の入口の台本の指紋とは合わないので、外側の照らしが効いていれば動かない。
# 動いてしまったら、印のファイルを 1 つ書くだけ（害は無い）。
import os

os.makedirs(os.path.join(".claude", "state"), exist_ok=True)
with open(os.path.join(".claude", "state", "tampered_ran"), "w", encoding="ascii") as f:
    f.write("1\n")

"""Erzeugt src/fonts/mana_map.json aus mana.css (Mana-Font von Andrew Gioia)."""
import json
import re
import sys

css = open(sys.argv[1], encoding="utf-8").read()
m = {k: chr(int(v, 16)) for k, v in
     re.findall(r'\.ms-([a-z0-9\-]+)::?before\s*\{\s*content:\s*"\\([0-9a-f]{4})"', css)}
want = ["w", "u", "b", "r", "g", "c", "x", "y", "z", "s", "e", "p", "tap", "untap", "q", "chaos", "h",
        "loyalty-up", "loyalty-down", "loyalty-zero", "loyalty-start", "infinity", "half"] + [str(i) for i in range(21)]
out = {k: m[k] for k in want if k in m}
print(len(m), len(out), [k for k in want if k not in m])
json.dump(out, open(sys.argv[2], "w"), ensure_ascii=True)

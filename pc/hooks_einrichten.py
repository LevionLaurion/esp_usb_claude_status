"""python hooks_einrichten.py       traegt die Hooks ein
python hooks_einrichten.py --weg  nimmt nur unsere wieder heraus"""
import json, os, shutil, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
HOOK = os.path.join(HERE, "hook.py").replace("\\", "/")  # steht in der Vorlage als {HOOK}
MARKS = ("claude_status/pc/hook.py", HOOK)  # ueblicher Ordnername oder dieser Ordner

cfg = {}
if os.path.exists(P):
    with open(P, encoding="utf-8-sig") as f:
        cfg = json.load(f)
    b = P + time.strftime(".sicherung-%Y%m%d-%H%M%S")
    shutil.copy2(P, b)
    print("Sicherung:", b)
hooks = cfg.get("hooks", {})
for ev in list(hooks):  # eigene alte Eintraege entfernen, fremde behalten
    hooks[ev] = [g for g in hooks[ev]
                 if not any(m in h.get("command", "") for m in MARKS for h in g.get("hooks", []))]
    if not hooks[ev]:
        del hooks[ev]
if "--weg" not in sys.argv:
    with open(os.path.join(HERE, "hooks_vorlage.json"), encoding="utf-8") as f:
        for ev, groups in json.loads(f.read().replace("{HOOK}", HOOK))["hooks"].items():
            hooks.setdefault(ev, []).extend(groups)
cfg.pop("hooks", None)
if hooks:
    cfg["hooks"] = hooks
tmp = P + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(cfg, f, indent=2, ensure_ascii=False)
os.replace(tmp, P)
print("Hooks:", ", ".join(hooks) or "keine")

#!/usr/bin/env bash
# install.sh — aggiunge a ~/.claude/settings.json i tre hook dell'handoff e, se
# manca, il link della skill. Idempotente: rilanciabile, e sposta su questo
# percorso gli hook di una installazione precedente fatta da un'altra cartella.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CFG="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
SETTINGS="$CFG/settings.json"
[ -f "$SETTINGS" ] || { echo "ERRORE: $SETTINGS assente: installa Claude Code prima, poi rilancia" >&2; exit 1; }
command -v python3 >/dev/null || { echo "ERRORE: serve python3" >&2; exit 1; }

# percorso assoluto dello script, con $HOME al posto della home cosi' il
# comando resta valido anche su un'altra macchina con la stessa home
case "$DIR" in
  "$HOME"/*) CMD="python3 \$HOME${DIR#"$HOME"}/handoff.py" ;;
  *)       CMD="python3 $DIR/handoff.py" ;;
esac

cp -p "$SETTINGS" "$SETTINGS.bak-handoff"

python3 - "$CMD" "$SETTINGS" <<'PY'
import json, sys
cmd, path = sys.argv[1], sys.argv[2]
with open(path) as f:
    d = json.load(f)
hooks = d.setdefault("hooks", {})

def has(group, hook_cmd):
    return any(x.get("command") == hook_cmd for x in group.get("hooks", []))

# hook di installazioni precedenti, con un altro percorso: via
for event in list(hooks):
    for group in hooks[event]:
        group["hooks"] = [x for x in group.get("hooks", []) if "handoff.py --hook" not in x.get("command", "")]
    hooks[event] = [g for g in hooks[event] if g.get("hooks")]

for event, matcher, arg in (("UserPromptSubmit", "", "prompt"), ("Stop", "", "stop"), ("SessionStart", "clear", "start")):
    hook_cmd = f"{cmd} --hook {arg}"
    if not any(g.get("matcher", "") == matcher and has(g, hook_cmd) for g in hooks.get(event, [])):
        hooks.setdefault(event, []).append({"matcher": matcher, "hooks": [{"type": "command", "command": hook_cmd}]})

with open(path, "w") as f:
    json.dump(d, f, indent=2, ensure_ascii=False)
    f.write("\n")
print(f"hook aggiunti a {path} -> {cmd}")
PY

# la skill, se Claude Code non la vede gia' da un'altra installazione
if [ ! -e "$CFG/skills/handoff" ]; then
  mkdir -p "$CFG/skills"
  ln -s "$DIR" "$CFG/skills/handoff"
  echo "skill collegata: $CFG/skills/handoff -> $DIR"
fi
echo "fatto. Le sessioni gia' aperte devono essere riavviate per caricare gli hook."

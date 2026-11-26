#!/usr/bin/env python3
"""handoff.py — handoff di una sessione: salvataggio in /tmp, clear e ripresa.

Il flusso, a richiesta (l'utente chiede l'handoff quando serve):
  l'utente chiede l'handoff    ->  Claude scrive /tmp/<cartella>-handoff-<data>.md (skill `handoff`)
  fine del turno               ->  la sessione si azzera da sola (/clear) e riparte dal file

HANDOFF_MB (default 15000, cioe' mai) e' la soglia di proposta automatica,
per chi la vuole: transcript >= HANDOFF_MB -> Claude propone, una volta ogni
HANDOFF_STEP_MB.

Hook:
  --hook prompt   UserPromptSubmit: una proposta ogni HANDOFF_STEP_MB (5) MB
  --hook stop     Stop: se in questo turno e' stato scritto un handoff, lancia --drive
  --hook start    SessionStart (matcher clear): inietta l'ultimo file, se recente
Mai un errore su stderr: un hook rotto non deve disturbare la sessione.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import time

THRESHOLD_MB = float(os.environ.get("HANDOFF_MB", "15000"))
STEP_MB = float(os.environ.get("HANDOFF_STEP_MB", "5"))
TTL_HOURS = float(os.environ.get("HANDOFF_TTL_HOURS", "24"))
STATE_DIR = "/tmp/claude-handoff-state"


def project(cwd):
    return os.path.basename(os.path.realpath(cwd)) or "root"


def state_path(session_id):
    return os.path.join(STATE_DIR, str(session_id or "unknown") + ".json")


def read_state(session_id):
    try:
        return json.load(open(state_path(session_id)))
    except (OSError, ValueError):
        return {}


def write_state(session_id, state):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(state_path(session_id), "w") as f:
        json.dump(state, f)


def latest_handoff(cwd):
    """Il file di handoff piu' recente di questa cartella, se piu' giovane di TTL_HOURS."""
    files = glob.glob(os.path.join("/tmp", project(cwd) + "-handoff-*.md"))
    files = [f for f in files if time.time() - os.path.getmtime(f) < TTL_HOURS * 3600]
    return max(files, key=os.path.getmtime) if files else None


def emit(event, context=None, message=None):
    out = {}
    if context:
        out["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": context}
    if message:
        out["systemMessage"] = message
    if out:
        print(json.dumps(out))


def find_tui(session_id=None):
    """(id e pid del pane tmux) della sessione che ha lanciato questo hook; ('' , 0) se non e' in tmux.

    Si appoggia a `<config dir>/sessions/<pid>.json`, il registro che Claude Code tiene per ogni
    suo processo: una sessione interattiva porta il campo `tmux`; un job in background no, e il
    suo pane e' quello della sessione interattiva che lo parcheggia (`parkedJobId`). Prima si
    risaliva l'albero dei processi cercando `claude`, e per un job in background non si trovava
    nulla: il clear non partiva mai."""
    sessions = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "sessions")
    rec, pid = None, os.getpid()
    for _ in range(10):
        try:
            rec = json.load(open(os.path.join(sessions, f"{pid}.json")))
            break
        except (OSError, ValueError):
            ppid = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
            if not ppid.isdigit() or int(ppid) <= 1:
                return "", 0
            pid = int(ppid)
    if not rec or not shutil.which("tmux"):
        return "", 0
    pane = str(rec.get("tmux") or "").rsplit(".", 1)[-1]
    if not pane.startswith("%"):
        short = str(rec.get("sessionId") or session_id or "")[:8]
        for f in glob.glob(os.path.join(sessions, "*.json")):
            try:
                other = json.load(open(f))
            except (OSError, ValueError):
                continue
            if short and other.get("parkedJobId") == short and other.get("tmux"):
                pane = str(other["tmux"]).rsplit(".", 1)[-1]
                break
    if not pane.startswith("%"):
        return "", 0
    pane_pid = subprocess.run(["tmux", "display-message", "-p", "-t", pane, "#{pane_pid}"],
                              capture_output=True, text=True).stdout.strip()
    return (pane, int(pane_pid)) if pane_pid.isdigit() else ("", 0)


def drive(pane, pane_pid, path, transcript):
    """Attende la fine vera del turno, poi /clear e "continue from <file>" nel pane."""
    time.sleep(3)
    last, stable = None, 0
    for _ in range(90):  # fino a 3 minuti; poi la sessione e' ancora attiva e non la interrompo
        try:
            size = os.path.getsize(transcript)
        except OSError:
            size = -1
        stable = stable + 1 if size == last else 0
        last = size
        if stable >= 2:  # transcript fermo da 4 secondi
            break
        time.sleep(2)
    else:
        return
    current = subprocess.run(["tmux", "display-message", "-p", "-t", pane, "#{pane_pid}"],
                             capture_output=True, text=True).stdout.strip()
    if current != str(pane_pid):
        return  # il pane non e' piu' quella sessione
    for wait, text in ((0, "/clear"), (8, f"continue from {path}")):
        time.sleep(wait)
        subprocess.run(["tmux", "send-keys", "-t", pane, "-l", text], capture_output=True)
        time.sleep(1)
        subprocess.run(["tmux", "send-keys", "-t", pane, "Enter"], capture_output=True)


def on_prompt(data):
    transcript, session_id = data.get("transcript_path"), data.get("session_id")
    prompt = data.get("prompt")
    if not transcript or not os.path.exists(transcript) or not isinstance(prompt, str):
        return
    mb = os.path.getsize(transcript) / 1e6
    state = read_state(session_id)
    state["prompt_at"] = time.time()
    step = int((mb - THRESHOLD_MB) // STEP_MB)  # 0 alla soglia, 1 a +5 MB, ...
    try:
        write_state(session_id, state)
    except OSError:
        return
    # Il contesto torna a OGNI prompt sopra la soglia: se il modello salta la
    # richiesta al primo giro (visto con glm-5.3-flash), la fa al successivo.
    if mb >= THRESHOLD_MB and not prompt.startswith("/"):
        emit("UserPromptSubmit",
             f"[handoff] This session's transcript is {mb:.1f} MB (handoff threshold {THRESHOLD_MB:g} MB), "
             f"handoff step {step}. If you have not asked the user about a handoff at this step yet, end your "
             "reply with ONE line asking whether to save status, pending tasks and next steps to /tmp, so the "
             "session can start over from that file. If you already asked at this step and the answer was not "
             "yes, do not ask again. Only if the user says yes: use the `handoff` skill to write the file.")


def on_stop(data):
    session_id = data.get("session_id")
    if data.get("agent_id") or data.get("team_name"):
        return  # un subagente o un teammate, non la sessione
    state = read_state(session_id)
    path = latest_handoff(data.get("cwd") or os.getcwd())
    if not path or not state.get("prompt_at") or os.path.getmtime(path) <= state["prompt_at"]:
        return  # nessun handoff scritto in questo turno
    state["prompt_at"] = 0  # un solo clear per handoff
    try:
        write_state(session_id, state)
    except OSError:
        pass
    pane, pane_pid = find_tui(session_id)
    if not pane or not data.get("transcript_path"):
        emit("Stop", message=f"Handoff salvato in {path}: fai /clear e poi scrivi \"continue from {path}\".")
        return
    subprocess.Popen([sys.executable, os.path.realpath(__file__), "--drive", pane, str(pane_pid),
                      path, data["transcript_path"]],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def on_start(data):
    path = latest_handoff(data.get("cwd") or os.getcwd())
    if not path:
        return
    with open(path, errors="replace") as f:
        body = f.read(24000)
    emit("SessionStart",
         "[handoff] This session started over (/clear) from a handoff file saved by the previous session in "
         "this directory. When the user writes, open with a two-line recap of where things stand and continue "
         f"from its next steps. File: {path}\n\n{body}")


def main():
    try:
        if len(sys.argv) > 1 and sys.argv[1] == "--drive":
            drive(*sys.argv[2:6])
            return
        if len(sys.argv) > 1 and sys.argv[1] == "--find-tui":  # diagnosi: quale pane toccherebbe
            print(*find_tui())
            return
        event = sys.argv[sys.argv.index("--hook") + 1]
        data = json.load(sys.stdin)
    except (ValueError, OSError):
        return
    if event == "prompt":
        on_prompt(data)
    elif event == "stop":
        on_stop(data)
    elif event == "start":
        on_start(data)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass

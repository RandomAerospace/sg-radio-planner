"""Desktop window for the planner. Starts the local server if it is not already running, and stops it on closing if it started it.
Runs with the Python that started it: the bundled one after installing, or .venv from source.
From source: .venv/Scripts/pythonw.exe desktop.pyw     Make the shortcut: powershell -File desktop-shortcut.ps1"""
import ctypes, json, os, pathlib, subprocess, sys, time, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
PORT = int(os.environ.get("PLANNER_PORT", 8317)); URL = f"http://localhost:{PORT}"; TITLE = "SG Radio Planner"
DATA = ROOT / "data"; DATA.mkdir(exist_ok=True); LOG = DATA / "desktop-server.log"  # the server started by hand keeps server.log locked
user32 = ctypes.WinDLL("user32"); kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def fail(text):
    user32.MessageBoxW(None, text, TITLE, 0x10); sys.exit(1)


def up():
    """True when the planner's own server answers on the port"""
    try:
        url = f"http://127.0.0.1:{PORT}/api/status"
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=2) as r:
            if r.geturl() != url or r.headers.get_content_type() != "application/json":
                return False
            status = json.loads(r.read(16384))
            return (isinstance(status, dict) and status.get("service") == "sg-radio-planner"
                    and status.get("api") == 1 and isinstance(status.get("state"), str))
    except (OSError, ValueError): return False


def start_server():
    log = open(LOG, "w")
    p = subprocess.Popen([str(pathlib.Path(sys.executable).with_name("python.exe")), "-u", "server.py", "--port", str(PORT)], cwd=ROOT, stdout=log, stderr=log, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(120):
        if up(): return p
        if p.poll() is not None: break
        time.sleep(0.25)
    p.kill(); tail = LOG.read_text(errors="replace")[-600:]
    fail(f"The planner's server did not start on port {PORT}. Another program may be using that port.\n\nLog: {LOG}\n\n{tail}")


def main():
    # one window only: a second start brings the first to the front
    global mutex
    mutex = kernel32.CreateMutexW(None, False, f"SGRadioPlanner{PORT}")
    if ctypes.get_last_error() == 183:
        h = user32.FindWindowW(None, TITLE)
        if h:
            if user32.IsIconic(h): user32.ShowWindow(h, 9)
            user32.SetForegroundWindow(h)
        return
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SGRadioPlanner")  # own taskbar button, not Python's
    server = None if up() else start_server()
    try:
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.create_window(TITLE, URL, width=1440, height=900, min_size=(390, 600), background_color="#111318", text_select=True)
        webview.start(private_mode=False, storage_path=str(DATA / "desktop"), icon=str(ROOT / "app/planner.ico"))
    finally:
        if server: server.terminate()


try: main()
except Exception as e: fail(f"{type(e).__name__}: {e}")

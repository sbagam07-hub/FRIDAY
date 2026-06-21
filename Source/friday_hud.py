from __future__ import annotations

import argparse
import uuid
import json
import mimetypes
import os
import re
import shutil
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore

from friday_runtime import build_friday_agent
from friday_tts import PiperTTS


ROOT = Path(__file__).resolve().parent
HUD_ROOT = ROOT / "hud"


class FridayHUDServer:
    def __init__(self, live_local: bool = False, speak: bool = True, browser: str | None = None) -> None:
        self.agent = build_friday_agent(
            dry_run=not live_local,
            local_dry_run=not live_local,
            web_dry_run=False,
            web_browser=browser,
        )
        self.tts = PiperTTS()
        self.speak = speak
        self.started_at = time.time()
        self.last_net = psutil.net_io_counters() if psutil is not None else None
        self.last_net_time = time.time()
        self.lock = threading.Lock()
        self.jobs: dict[str, dict[str, object]] = {}

    @staticmethod
    def _terminal_log(job_id: str, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        print(f"[{stamp}] FRIDAY {job_id[:8]} | {message}", flush=True)

    def ask(self, text: str, speak: bool | None = None) -> dict[str, object]:
        response = self.agent.handle(text)
        visible = self._visible_answer(response.message)
        should_speak = self.speak if speak is None else speak
        if should_speak:
            threading.Thread(target=self.tts.speak, args=(self._spoken_answer(visible),), daemon=True).start()

        evidence = self._extract_evidence(response.message)
        return {
            "message": response.message,
            "visible": visible,
            "evidence": evidence,
            "sources": self._extract_sources(evidence),
            "route": response.decision.route.value,
            "reason": response.decision.reason,
            "canonical": response.decision.canonical_text,
        }

    def start_job(self, text: str, speak: bool | None = None) -> str:
        job_id = uuid.uuid4().hex
        self.jobs[job_id] = {
            "id": job_id,
            "state": "running",
            "text": text,
            "startedAt": time.time(),
            "stage": "routing",
            "progress": ["Received command", "Routing request"],
        }
        self._terminal_log(job_id, f"Received command: {text}")
        threading.Thread(target=self._run_job, args=(job_id, text, speak), daemon=True).start()
        return job_id

    def get_job(self, job_id: str) -> dict[str, object]:
        return self.jobs.get(job_id, {"id": job_id, "state": "missing", "error": "Unknown job"})

    def _run_job(self, job_id: str, text: str, speak: bool | None) -> None:
        try:
            self.jobs[job_id]["stage"] = "routing request"
            self._terminal_log(job_id, "Routing request")
            
            def progress_callback(msg: str) -> None:
                cleaned = " ".join(str(msg).split())
                if not cleaned:
                    return
                progress = self.jobs[job_id]["progress"]
                if not progress or progress[-1] != cleaned:
                    progress.append(cleaned)
                self.jobs[job_id]["stage"] = cleaned[:80]
                self._terminal_log(job_id, cleaned)
            
            original_agent = self.agent
            try:
                from friday_handlers import WebHandler
                for handler in [original_agent.web]:
                    if isinstance(handler, WebHandler):
                        handler.progress_callback = progress_callback
            except Exception:
                pass
            
            result = self.ask(text, speak=speak)
            self.jobs[job_id]["progress"].append(f"Route selected: {result.get('route', 'unknown')}")
            self._terminal_log(job_id, f"Route selected: {result.get('route', 'unknown')}")
            if result.get("reason"):
                self.jobs[job_id]["progress"].append(f"Reason: {result['reason']}")
                self._terminal_log(job_id, f"Reason: {result['reason']}")
            self._terminal_log(job_id, "Done")
            self.jobs[job_id].update(
                {
                    "state": "done",
                    "stage": "complete",
                    "finishedAt": time.time(),
                    "result": result,
                }
            )
        except Exception as error:
            self.jobs[job_id].update(
                {
                    "state": "error",
                    "stage": "failed",
                    "finishedAt": time.time(),
                    "error": str(error),
                }
            )

    def stats(self) -> dict[str, object]:
        with self.lock:
            if psutil is not None:
                net = psutil.net_io_counters()
                now = time.time()
                elapsed = max(now - self.last_net_time, 0.1)
                down = (net.bytes_recv - self.last_net.bytes_recv) / elapsed
                up = (net.bytes_sent - self.last_net.bytes_sent) / elapsed
                self.last_net = net
                self.last_net_time = now
            else:
                down = 0.0
                up = 0.0

        disk_root = Path.home().anchor or "C:\\"
        disk = shutil.disk_usage(disk_root)
        if psutil is not None:
            battery = psutil.sensors_battery()
            memory = psutil.virtual_memory()
            cpu_freq = psutil.cpu_freq()
            processes = sorted(
                psutil.process_iter(["name", "memory_percent"]),
                key=lambda proc: proc.info.get("memory_percent") or 0,
                reverse=True,
            )[:8]
            cpu = psutil.cpu_percent(interval=None)
            cores = psutil.cpu_count(logical=True)
            uptime_seconds = int(time.time() - psutil.boot_time())
        else:
            battery = None
            memory = None
            cpu_freq = None
            processes = []
            cpu = 0.0
            cores = None
            uptime_seconds = 0

        return {
            "cpu": cpu,
            "cpuCores": cores,
            "cpuFreq": round(cpu_freq.current, 0) if cpu_freq else None,
            "memory": memory.percent if memory else None,
            "memoryUsedGb": round(memory.used / (1024 ** 3), 2) if memory else None,
            "memoryTotalGb": round(memory.total / (1024 ** 3), 2) if memory else None,
            "disk": round((disk.used / disk.total) * 100, 1),
            "diskUsedGb": round(disk.used / (1024 ** 3), 1),
            "diskTotalGb": round(disk.total / (1024 ** 3), 1),
            "battery": battery.percent if battery else None,
            "plugged": battery.power_plugged if battery else None,
            "netDownKb": round(down / 1024, 1),
            "netUpKb": round(up / 1024, 1),
            "uptimeSeconds": uptime_seconds,
            "sessionSeconds": int(time.time() - self.started_at),
            "processes": [
                {
                    "name": proc.info.get("name") or "?",
                    "memory": round(proc.info.get("memory_percent") or 0, 1),
                }
                for proc in processes
            ],
        }

    @staticmethod
    def _visible_answer(message: str) -> str:
        visible = message
        for marker in ("\nSources:", "\nDebug trace:"):
            if marker in visible:
                visible = visible.split(marker, 1)[0]
        return visible.strip()

    @staticmethod
    def _extract_evidence(message: str) -> str:
        marker = "Sources:"
        if marker not in message:
            return ""
        evidence = message.split(marker, 1)[1]
        if "\nDebug trace:" in evidence:
            evidence = evidence.split("\nDebug trace:", 1)[0]
        return evidence.strip()

    @staticmethod
    def _extract_sources(evidence: str) -> list[str]:
        sources = []
        for raw_line in evidence.splitlines():
            line = raw_line.strip().removeprefix("-").strip()
            if line.startswith(("http://", "https://")) and line not in sources:
                sources.append(line)
        return sources

    @staticmethod
    def _spoken_answer(message: str) -> str:
        cleaned = re.sub(r"https?://(?:www\.)?([^/\s]+)[^\s]*", r"\1", message)
        cleaned = cleaned.replace("www.", "")
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned


def make_handler(app: FridayHUDServer):
    class Handler(BaseHTTPRequestHandler):
        server_version = "FRIDAYHUD/1.0"

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/stats":
                self._json(app.stats())
                return
            if parsed.path == "/api/job":
                query = dict(part.split("=", 1) for part in parsed.query.split("&") if "=" in part)
                self._json(app.get_job(query.get("id", "")))
                return

            path = parsed.path.strip("/") or "index.html"
            file_path = (HUD_ROOT / path).resolve()
            if not str(file_path).startswith(str(HUD_ROOT.resolve())) or not file_path.exists():
                self.send_error(404)
                return

            content_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
            data = file_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/ask":
                self.send_error(404)
                return

            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self.send_error(400, "Invalid JSON")
                return

            text = str(payload.get("text", "")).strip()
            if not text:
                self._json({"error": "No text provided"}, status=400)
                return

            speak = payload.get("speak")
            job_id = app.start_job(text, speak=speak if isinstance(speak, bool) else None)
            self._json({"jobId": job_id, "state": "running"})

        def log_message(self, format: str, *args) -> None:
            return

        def _json(self, data: dict[str, object], status: int = 200) -> None:
            raw = json.dumps(data).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                return

    return Handler


def _open_browser(url: str, browser_name: str | None = None) -> None:
    if browser_name:
        browser_name = browser_name.strip().lower()
    if browser_name in {"chrome", "google-chrome", "google chrome"}:
        chrome_paths = [
            Path(os.environ.get("PROGRAMFILES", "C:\\Program Files")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", "C:\\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
        ]
        for path in chrome_paths:
            if path.exists():
                try:
                    webbrowser.register("chrome-local", None, webbrowser.BackgroundBrowser(str(path)))
                    webbrowser.get("chrome-local").open(url)
                    return
                except webbrowser.Error:
                    pass
    if browser_name and browser_name != "default":
        try:
            webbrowser.get(browser_name).open(url)
            return
        except webbrowser.Error:
            pass
    webbrowser.open(url)


def main(
    live_local: bool = True,
    no_voice: bool = False,
    host: str = "0.0.0.0",
    port: int = 8787,
    browser: str = "chrome",
    no_open: bool = False,
) -> None:
    parser = argparse.ArgumentParser(description="Run the FRIDAY holographic HUD.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--live-local", action="store_true", help="Allow local PC actions.")
    group.add_argument("--dry-run", action="store_true", help="Keep local actions in dry-run mode.")
    parser.add_argument("--no-voice", action="store_true", help="Do not speak replies.")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--browser", default="chrome", help="Browser to open the HUD in (chrome or default).")
    parser.add_argument("--no-open", action="store_true", help="Do not open the browser automatically.")
    if any((live_local != True, no_voice != False, host != "0.0.0.0", port != 8787, browser != "chrome", no_open != False)):
        args = argparse.Namespace(
            live_local=live_local,
            dry_run=not live_local,
            no_voice=no_voice,
            host=host,
            port=port,
            browser=browser,
            no_open=no_open,
        )
    else:
        args = parser.parse_args()

    actual_live_local = not getattr(args, "dry_run", False)
    app = FridayHUDServer(live_local=actual_live_local, speak=not args.no_voice, browser=args.browser)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(app))
    url = f"http://{args.host}:{args.port}/"
    open_url = f"http://127.0.0.1:{args.port}/" if args.host == "0.0.0.0" else url
    print(f"FRIDAY HUD bound to {args.host}:{args.port}")
    print(f"Open FRIDAY HUD in your browser at {open_url}")
    if not args.no_open:
        _open_browser(open_url, args.browser)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

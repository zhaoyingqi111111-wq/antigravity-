#!/usr/bin/env python3
import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

WINDOW_SECONDS = 120
REGION_PATTERNS = (
    ('Detected location', re.compile(r'Detected location\s*:\s*[A-Z]{2}\b', re.IGNORECASE)),
    ('User location is not supported', re.compile(r'User location is not supported', re.IGNORECASE)),
    ('location not eligible', re.compile(r'not eligible for this service', re.IGNORECASE)),
    ('LOCATION_NOT_ELIGIBLE', re.compile(r'LOCATION_NOT_ELIGIBLE', re.IGNORECASE)),
    ('UNSUPPORTED_LOCATION', re.compile(r'UNSUPPORTED_LOCATION', re.IGNORECASE)),
)
CLI_REGION_BLOCKED = re.compile(
    r'User location is not supported|not eligible for this service|'
    r'FAILED_PRECONDITION|LOCATION_NOT_ELIGIBLE|UNSUPPORTED_LOCATION',
    re.IGNORECASE,
)
FETCH_PATTERN = re.compile(r'fetch_config', re.IGNORECASE)
TIMESTAMP_PATTERNS = (
    re.compile(r'(?P<date>\d{4}-\d{2}-\d{2})[ T](?P<time>\d{2}:\d{2}:\d{2})'),
    re.compile(r'\b(?P<time>\d{2}:\d{2}:\d{2})\b'),
)
# 与 app 截图中的 Gemini Neon Extra High 保持一致。
CLI_MODEL = 'gemini-4-neon-xhigh'
CLI_PROBE_LOCK = threading.Lock()
CLI_STATE_LOCK = threading.Lock()
LAST_CLI_PROBE = {
    'status': 'unknown',
    'running': False,
    'checked_at': None,
    'model': CLI_MODEL,
    'message': '尚未执行 Antigravity CLI 实测',
}


def candidate_roots():
    home = Path.home()
    if platform.system() == 'Windows':
        roots = [
            Path(os.environ.get('APPDATA', home / 'AppData' / 'Roaming')),
            Path(os.environ.get('LOCALAPPDATA', home / 'AppData' / 'Local')),
        ]
        return [
            roots[0] / 'Antigravity',
            roots[1] / 'Antigravity',
            roots[0] / 'Google' / 'Antigravity',
            roots[1] / 'Google' / 'Antigravity',
            roots[0] / 'com.google.antigravity',
            roots[1] / 'com.google.antigravity',
        ]
    return [
        home / 'Library' / 'Application Support' / 'Antigravity',
        home / 'Library' / 'Logs' / 'Antigravity',
        home / 'Library' / 'Application Support' / 'com.google.antigravity',
        home / 'Library' / 'Logs' / 'com.google.antigravity',
        home / 'Library' / 'Application Support' / 'Google' / 'Antigravity',
        home / 'Library' / 'Logs' / 'Google' / 'Antigravity',
    ]


def choose_log(explicit):
    if explicit:
        path = Path(explicit).expanduser()
        return path if path.is_file() else None
    env_path = os.environ.get('ANTIGRAVITY_LANGUAGE_SERVER_LOG')
    if env_path:
        path = Path(env_path).expanduser()
        if path.is_file():
            return path
    if platform.system() == 'Windows':
        appdata = Path(os.environ.get('APPDATA', Path.home() / 'AppData' / 'Roaming'))
        local_appdata = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData' / 'Local'))
        direct_paths = (
            appdata / 'Antigravity' / 'language_server.log',
            local_appdata / 'Antigravity' / 'language_server.log',
            appdata / 'Google' / 'Antigravity' / 'language_server.log',
            local_appdata / 'Google' / 'Antigravity' / 'language_server.log',
        )
    else:
        direct_paths = (
            Path.home() / 'Library' / 'Logs' / 'Antigravity' / 'language_server.log',
        )
    for direct in direct_paths:
        if direct.is_file():
            return direct
    matches = []
    for root in candidate_roots():
        if not root.is_dir():
            continue
        try:
            matches.extend(p for p in root.rglob('language_server.log') if p.is_file())
        except OSError:
            continue
    if not matches:
        return None
    return max(matches, key=lambda p: p.stat().st_mtime)


def parse_timestamp(line, fallback):
    for pattern in TIMESTAMP_PATTERNS:
        match = pattern.search(line)
        if not match:
            continue
        try:
            if match.groupdict().get('date'):
                return datetime.strptime(
                    match.group('date') + ' ' + match.group('time'), '%Y-%m-%d %H:%M:%S'
                )
            parsed = datetime.strptime(match.group('time'), '%H:%M:%S')
            current = datetime.now()
            result = current.replace(
                hour=parsed.hour, minute=parsed.minute, second=parsed.second, microsecond=0
            )
            if result - current > timedelta(minutes=5):
                result -= timedelta(days=1)
            return result
        except ValueError:
            continue
    return fallback


def language_server_running():
    try:
        if platform.system() == 'Windows':
            result = subprocess.run(
                ['tasklist', '/FO', 'CSV', '/NH'],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, timeout=3,
            )
            return bool(re.search(r'language_server(?:\.exe)?', result.stdout, re.IGNORECASE))
        result = subprocess.run(
            ['/usr/bin/pgrep', '-f', 'Resources/bin/language_server'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
        )
        return result.returncode == 0
    except Exception:
        return False


def classify_region(line):
    detected = re.search(r'Detected location\s*:\s*([A-Za-z]{2})\b', line, re.IGNORECASE)
    if detected:
        code = detected.group(1).upper()
        return ('blocked' if code == 'CN' else 'detected_other', 'Detected location: ' + code)
    for name, pattern in REGION_PATTERNS:
        if name == 'Detected location':
            continue
        if pattern.search(line):
            return 'blocked', name
    return None


def read_status(log_path):
    now = datetime.now()
    if log_path is None:
        return {
            'status': 'unknown', 'source_found': False, 'age_seconds': None,
            'message': '未找到 language_server.log', 'recent_region_errors': 0,
            'last_region_event': None, 'last_fetch_failure': None,
            'language_server_running': False, 'log_modified': None,
            'log_age_seconds': None,
        }
    try:
        stat = log_path.stat()
        modified = datetime.fromtimestamp(stat.st_mtime)
        with log_path.open('rb') as handle:
            handle.seek(max(0, stat.st_size - 1024 * 1024))
            content = handle.read().decode('utf-8', errors='replace')
    except (OSError, ValueError):
        return {
            'status': 'unknown', 'source_found': False, 'age_seconds': None,
            'message': '无法读取 language_server.log', 'recent_region_errors': 0,
            'last_region_event': None, 'last_fetch_failure': None,
            'language_server_running': language_server_running(),
            'log_modified': None, 'log_age_seconds': None,
        }

    region_events = []
    fetch_failures = []
    for index, line in enumerate(content.splitlines()):
        region = classify_region(line)
        if region:
            ts = parse_timestamp(line, modified)
            region_events.append((ts, index, region[0], region[1]))
        elif FETCH_PATTERN.search(line) and 'failed' in line.lower():
            ts = parse_timestamp(line, modified)
            fetch_failures.append((ts, index, line))

    last_region = max(region_events, key=lambda item: (item[0], item[1])) if region_events else None
    last_fetch = max(fetch_failures, key=lambda item: (item[0], item[1])) if fetch_failures else None
    recent_region = [event for event in region_events if (now - event[0]).total_seconds() <= WINDOW_SECONDS]
    recent_blocked = [event for event in recent_region if event[2] == 'blocked']
    recent_other = [event for event in recent_region if event[2] == 'detected_other']
    recent_fetch = [event for event in fetch_failures if (now - event[0]).total_seconds() <= WINDOW_SECONDS]

    def fmt(dt):
        return dt.strftime('%Y-%m-%d %H:%M:%S')

    last_event_payload = None
    age = None
    if last_region:
        age = max(0, int((now - last_region[0]).total_seconds()))
        last_event_payload = {
            'kind': last_region[3],
            'type': last_region[2],
            'time': fmt(last_region[0]),
            'age_seconds': age,
        }

    last_fetch_payload = None
    if last_fetch:
        line = last_fetch[2]
        if any(pattern.search(line) for _, pattern in REGION_PATTERNS):
            kind = '地区判定失败'
        elif 'context deadline exceeded' in line:
            kind = 'timeout'
        elif 'connection refused' in line:
            kind = 'connection refused'
        elif 'connection reset' in line:
            kind = 'connection reset'
        elif 'handshake timeout' in line:
            kind = 'TLS handshake timeout'
        elif 'EOF' in line:
            kind = 'EOF'
        else:
            kind = '其他失败'
        last_fetch_payload = {
            'time': fmt(last_fetch[0]),
            'kind': kind,
            'age_seconds': max(0, int((now - last_fetch[0]).total_seconds())),
        }

    running = language_server_running()
    log_age = max(0, int((now - modified).total_seconds()))
    latest_region = max(recent_region, key=lambda event: (event[0], event[1])) if recent_region else None
    latest_fetch = max(recent_fetch, key=lambda event: (event[0], event[1])) if recent_fetch else None

    if latest_region and latest_region[2] == 'blocked':
        status = 'blocked'
        message = '最近两分钟检测到 CN 地区或地区不受支持（%s）' % latest_region[3]
    elif latest_fetch and (not latest_region or (latest_fetch[0], latest_fetch[1]) >= (latest_region[0], latest_region[1])):
        status = 'unknown'
        message = '最近两分钟有 fetch_config 网络失败，无法确认反重力可用性'
    elif not running:
        status = 'unknown'
        message = 'language_server 未运行，无法判断反重力可用性'
    elif log_age > WINDOW_SECONDS:
        status = 'unknown'
        message = 'language_server.log 最近 %d 秒没有更新，无法确认反重力可用性' % log_age
    elif latest_region and latest_region[2] == 'detected_other':
        status = 'unknown'
        message = '日志记录为 %s，但这不能证明 Antigravity 可用' % latest_region[3]
    else:
        status = 'unknown'
        message = '日志没有给出可用性结论，请运行 Antigravity CLI 实测'

    return {
        'status': status,
        'source_found': True,
        'age_seconds': age,
        'message': message,
        'recent_region_errors': len(recent_blocked),
        'last_region_event': last_event_payload,
        'last_fetch_failure': last_fetch_payload,
        'language_server_running': running,
        'log_modified': fmt(modified),
        'log_age_seconds': log_age,
    }


def find_agy():
    located = shutil.which('agy')
    if located:
        return located
    for candidate in (
        Path.home() / '.local' / 'bin' / 'agy',
        Path('/opt/homebrew/bin/agy'),
        Path('/usr/local/bin/agy'),
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def current_cli_probe():
    with CLI_STATE_LOCK:
        return dict(LAST_CLI_PROBE)


def perform_cli_probe(started):
    try:
        executable = find_agy()
        if not executable:
            result = {
                'status': 'unknown', 'running': False, 'checked_at': started,
                'model': CLI_MODEL, 'message': '找不到 agy CLI，无法实测',
            }
        else:
            prompt = (
                '只做一次最小服务连通性请求。不要调用工具，不要读取或修改任何本机文件。'
                '若服务请求成功，只回复 OK。'
            )
            try:
                with tempfile.TemporaryDirectory(prefix='antigravity-probe-') as workspace:
                    completed = subprocess.run(
                        [executable, '-p', prompt, '--model', CLI_MODEL,
                         '--no-server', '--sandbox', '--mode', 'plan'],
                        cwd=workspace, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, errors='replace', timeout=45, check=False,
                    )
                output = completed.stdout or ''
                if CLI_REGION_BLOCKED.search(output):
                    result = {
                        'status': 'blocked', 'running': False, 'checked_at': started,
                        'model': CLI_MODEL,
                        'message': 'Antigravity CLI 返回地区限制：User location is not supported for the API use',
                    }
                elif completed.returncode == 0 and re.search(r'\bOK\b', output, re.IGNORECASE):
                    result = {
                        'status': 'available', 'running': False, 'checked_at': started,
                        'model': CLI_MODEL, 'message': 'Antigravity CLI 请求成功并收到 OK',
                    }
                else:
                    result = {
                        'status': 'unknown', 'running': False, 'checked_at': started,
                        'model': CLI_MODEL,
                        'message': 'CLI 请求未能确认可用性（退出码 %d）' % completed.returncode,
                    }
            except subprocess.TimeoutExpired:
                result = {
                    'status': 'unknown', 'running': False, 'checked_at': started,
                    'model': CLI_MODEL, 'message': 'CLI 请求超过 45 秒，无法确认可用性',
                }
            except OSError:
                result = {
                    'status': 'unknown', 'running': False, 'checked_at': started,
                    'model': CLI_MODEL, 'message': '无法启动 agy CLI，无法确认可用性',
                }
        with CLI_STATE_LOCK:
            LAST_CLI_PROBE.update(result)
        return current_cli_probe()
    finally:
        CLI_PROBE_LOCK.release()


def start_cli_probe():
    if not CLI_PROBE_LOCK.acquire(blocking=False):
        return current_cli_probe()
    started = datetime.now().isoformat(timespec='seconds')
    with CLI_STATE_LOCK:
        LAST_CLI_PROBE.update({
            'status': 'unknown',
            'running': True,
            'checked_at': started,
            'model': CLI_MODEL,
            'message': '正在请求 Antigravity CLI 服务',
        })
    try:
        thread = threading.Thread(target=perform_cli_probe, args=(started,), daemon=True)
        thread.start()
    except RuntimeError:
        with CLI_STATE_LOCK:
            LAST_CLI_PROBE.update({
                'status': 'unknown', 'running': False, 'checked_at': started,
                'model': CLI_MODEL, 'message': '无法启动 CLI 实测任务',
            })
        CLI_PROBE_LOCK.release()
    return current_cli_probe()


class Handler(BaseHTTPRequestHandler):
    explicit_log = None

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_GET(self):
        route = urlparse(self.path).path
        if route == '/health':
            self.send_json({'ok': True})
            return
        if route == '/cli-probe':
            payload = current_cli_probe()
            payload['ok'] = True
            self.send_json(payload)
            return
        if route == '/status':
            payload = read_status(choose_log(self.explicit_log))
            payload['ok'] = True
            payload['window_seconds'] = WINDOW_SECONDS
            payload['checked_at'] = datetime.now().isoformat(timespec='seconds')
            payload['cli_probe'] = current_cli_probe()
            self.send_json(payload)
            return
        self.send_json({'ok': False, 'message': 'use /health or /status'}, 404)

    def do_POST(self):
        route = urlparse(self.path).path
        if route == '/cli-probe':
            payload = start_cli_probe()
            payload['ok'] = True
            self.send_json(payload)
            return
        self.send_json({'ok': False, 'message': 'use /cli-probe'}, 404)

    def log_message(self, *_args):
        return


def main():
    parser = argparse.ArgumentParser(description='Antigravity language_server.log status service')
    parser.add_argument('--log', help='path to language_server.log')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    Handler.explicit_log = args.log or os.environ.get('ANTIGRAVITY_LANGUAGE_SERVER_LOG')
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f'listening on http://{args.host}:{args.port}', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()

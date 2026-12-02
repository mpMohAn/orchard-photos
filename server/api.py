"""Loopback-only HTTP API and production web server for a folder or combined workspace."""
import argparse
import errno
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
from urllib.parse import parse_qs, quote, urlparse
import urllib.request
import webbrowser

from server import photos
from server.diagnostics import LAST_ERROR, report
from server.indexing import IndexingControls
from server.library import IMAGE_ID, Library
from server.login import LoginLaunch
from server.semantic import Encoder
from server.updates import Updates
from server.watcher import FolderChanges
from server.window import Window, become_app, unavailable

ROOT = Path(__file__).resolve().parent.parent
APP = json.loads((ROOT / 'app.json').read_text(encoding='utf-8'))
RECENT_LIMIT = 10
WATCH_SECONDS = 60
# Between scans, the watch waits at least this many times as long as the last listing took, so a folder on a slow
# disk or network drive is listed less often.
WATCH_LISTING_FACTOR = 20
UPLOAD_LIMIT = 20 * 1024 * 1024
FORM_LIMIT = 64 * 1024
IMMUTABLE = 'private, max-age=31536000, immutable'
HOSTS = ('127.0.0.1', 'localhost', '[::1]')
# Sent with every response. The page runs only its own scripts, and no page can frame it.
SECURITY_HEADERS = {
    'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; object-src 'none'; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    'X-Frame-Options': 'DENY',
    'X-Content-Type-Options': 'nosniff',
}
# How long Show in folder waits to hear whether xdg-open found no app. One still running after this found one.
OPENER_SECONDS = 3


def default_data_dir() -> Path:
    """Where the cache and model live: the platform's per-user application data folder."""
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / APP['slug']
    if sys.platform == 'win32':
        # Local, not roaming, since the model is too large to follow the user between computers.
        return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / APP['slug']
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / APP['slug']


def reachable(path: str) -> bool:
    """Whether a remembered folder can be opened now. The Photos library opens through Photos, not as a folder."""
    return photos.available() if photos.is_library(Path(path)) else Path(path).is_dir()


def tilde(path: Path) -> str:
    """A path as people write it: the home folder shortened to ~."""
    try:
        return '~' + os.sep + str(path.relative_to(Path.home())) if path != Path.home() else '~'
    except ValueError:
        return str(path)


class App:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.indexing = IndexingControls(self.data_dir / 'indexing.json')
        self.login = LoginLaunch(self.data_dir)
        self.encoder = Encoder(self.data_dir / 'models')
        self.encoder.controls = self.indexing
        self.encoder.cpu_threads = self.indexing.threads
        self.recent_path = self.data_dir / 'recent.json'
        self.updates = Updates(self.data_dir / 'updates.json', APP['version'], f'{APP["name"]}/{APP["version"]}')
        self.library: Library | None = None
        self.window: Window | None = None
        self._lock = threading.Lock()

    def resolve(self, value, allow_missing=False) -> Path:
        # Explorer's Copy as path puts the path in quotes, which no folder name on Windows contains.
        text = str(value or '').strip().strip('"').strip()
        if not text:
            raise ValueError('Enter the path of a folder.')
        path = Path(text).expanduser()
        if photos.is_library(path):
            return self.photos_library(path)
        if not path.is_absolute():
            raise ValueError('Enter a full path, like C:\\Users\\you\\Pictures.' if sys.platform == 'win32' else 'Enter a full path, starting with / or ~.')
        try:
            path = path.resolve(strict=not allow_missing)
        except (OSError, RuntimeError):
            raise ValueError(f'{text} does not exist.') from None
        if not path.is_dir() and not (allow_missing and not path.exists()):
            raise ValueError(f'{text} is a file. Choose the folder that contains it.')
        if path.exists() and not os.access(path, os.R_OK | os.X_OK):
            raise ValueError(f'{text} cannot be read. Check its permissions.')
        if path == self.data_dir or self.data_dir in path.parents:
            raise ValueError(f'{text} is where {APP["name"]} keeps its cache. Choose a folder of images.')
        return path

    @staticmethod
    def photos_library(path: Path) -> Path:
        """The System Photo Library, the one Photos library Orchard can read, by the name Orchard keeps for it."""
        if not photos.available():
            raise ValueError('Only a Mac can open a Photos library. Export the photos to a folder instead.')
        if path != photos.LIBRARY:
            raise ValueError(f'{APP["name"]} can only open the library Photos uses as its System Photo Library. Choose '
                             'Photos library instead, or make this one the System Photo Library in Photos › Settings.')
        return path

    def open(self, value) -> Library:
        """Open one folder using the existing per-folder cache."""
        return self.open_many([str(value or '')])

    def open_many(self, values, restoring=False) -> Library:
        """Index selected, non-overlapping folders together in one persistent catalog."""
        if not isinstance(values, list) or not 1 <= len(values) <= 16 or any(not isinstance(value, str) for value in values):
            raise ValueError('Choose between 1 and 16 folder paths.')
        roots = tuple(sorted({self.resolve(value, allow_missing=restoring) for value in values}, key=str))
        if len(roots) > 1 and any(photos.is_library(root) for root in roots):
            raise ValueError('Open Apple Photos separately. A combined workspace supports image folders.')
        if any(left in right.parents for left in roots for right in roots if left != right):
            raise ValueError('Choose separate folders. A parent folder already includes its subfolders.')
        identity = str(roots[0]) if len(roots) == 1 else json.dumps([str(root) for root in roots])
        key = hashlib.sha256(identity.encode()).hexdigest()[:16]
        with self._lock:
            if self.library and self.library.roots == roots:
                return self.library
            library = Library(roots[0], self.data_dir / 'libraries' / key, self.encoder, roots=roots)
            temporary = None
            try:
                for root in reversed(roots):
                    self.remember(root)
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.data_dir, delete=False) as stream:
                    temporary = Path(stream.name)
                    json.dump([str(root) for root in roots], stream)
                temporary.replace(self.data_dir / 'workspace.json')
            except Exception:
                library.close()
                raise
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            if self.library:
                self.library.close()
            self.library = library
        threading.Thread(target=library.scan, daemon=True).start()
        return library

    def restore(self):
        """Restore a workspace, including cached entries on a temporarily missing drive."""
        try:
            paths = json.loads((self.data_dir / 'workspace.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            paths = None
        if paths:
            try:
                self.open_many(paths, restoring=True)
                return
            except ValueError:
                logging.warning('Saved workspace could not be restored')
        if self.recent() and reachable(self.recent()[0]):
            self.open(self.recent()[0])

    def prepare(self):
        """Set up visual search in the background: download the model if needed, then prepare the open folder."""
        if self.indexing.paused:
            return

        def run():
            try:
                self.encoder.load()
            except RuntimeError:
                return  # The status reports the failure, and setting up again retries.
            # The first description searched would otherwise wait while the text half of the model warms up.
            self.encoder.warm()
            if self.library:
                self.library.index()
        if not self.encoder.loaded:
            # Set now, so the page doesn't offer setup again while the thread starts.
            self.encoder.activity = self.encoder.activity or ('loading' if self.encoder.downloaded() else 'downloading')
        threading.Thread(target=run, daemon=True).start()

    def choose(self) -> str | None:
        """Ask for a folder with the window's dialog, or the system's in the browser. Returns None when cancelled."""
        start = self.library.folder if self.library else None
        if self.window:
            return self.window.choose_folder(start)
        command = picker_command(start)
        if not command:
            raise ValueError('Type the folder path instead.')
        return choose_folder(command)

    def close(self):
        if self.library:
            self.library.close()

    def current(self) -> Library:
        library = self.library
        if library is None:
            raise ValueError('Choose a folder of images first.')
        return library

    def recent(self) -> list[str]:
        try:
            saved = json.loads(self.recent_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []
        return [path for path in saved if isinstance(path, str)] if isinstance(saved, list) else []

    def remember(self, folder: Path):
        paths = [str(folder)] + [path for path in self.recent() if path != str(folder)]
        self.recent_path.write_text(json.dumps(paths[:RECENT_LIMIT]), encoding='utf-8')

    def forget(self, value):
        self.recent_path.write_text(json.dumps([path for path in self.recent() if path != str(value)]), encoding='utf-8')

    def status(self):
        library = self.library
        recent = [{'path': path, 'label': photos.NAME if photos.is_library(Path(path)) else tilde(Path(path)), 'available': reachable(path)}
                  for path in self.recent() if not library or path != str(library.folder)]
        result = {'app': APP['name'], 'version': APP['version'], 'platform': sys.platform, 'picker': self.window is not None or picker_command(None) is not None, 'recent': recent, 'folder': None, 'library': None,
                  'photos': str(photos.LIBRARY) if photos.available() else None,
                  'model': {'present': self.encoder.downloaded() or self.encoder.activity is not None,
                            'size': self.encoder.size}}
        if library:
            result['folder'] = {'path': str(library.folder), 'id': library.directory.name, 'photos': library.photos,
                                **({'label': photos.NAME, 'name': photos.NAME} if library.photos else
                                   {'label': tilde(library.folder), 'name': library.folder.name or str(library.folder)})}
            result['library'] = library.status()
        if library:
            prefixes = getattr(library.scanner.source, 'roots', {})
            result['folder']['roots'] = [{'path': str(root), 'name': root.name or str(root),
                                         'prefix': next((name for name, path in prefixes.items() if path == root), '')}
                                        for root in library.roots]
            if len(library.roots) > 1:
                result['folder'].update(name=f'{len(library.roots)} folders',
                                        label=' · '.join(tilde(root) for root in library.roots))
                result['recent'] = [item for item in recent if item['path'] not in {str(root) for root in library.roots}]
        return result


def picker_command(start: Path | None) -> list[str] | None:
    """The command that shows the system folder dialog, or None when this computer has none."""
    title = 'Choose a folder of images'
    if sys.platform == 'darwin':
        script = ['-e', 'on run argv', '-e', 'set prompt to item 1 of argv']
        if start:
            script += ['-e', 'POSIX path of (choose folder with prompt prompt default location (POSIX file (item 2 of argv)))']
        else:
            script += ['-e', 'POSIX path of (choose folder with prompt prompt)']
        return ['osascript', *script, '-e', 'end run', title, *([str(start)] if start else [])]
    if shutil.which('zenity'):
        return ['zenity', '--file-selection', '--directory', f'--title={title}', *([f'--filename={start}/'] if start else [])]
    if shutil.which('kdialog'):
        return ['kdialog', '--title', title, '--getexistingdirectory', *([str(start)] if start else [])]
    return None


def choose_folder(command: list[str]):
    """Ask with the system folder dialog. Returns None when cancelled."""
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def wsl_explorer() -> str | None:
    """Under WSL, which has no file manager or browser of its own, the path of Windows' Explorer, which can show a file
    or open an address instead. None elsewhere, or when WSL can't start Windows programs."""
    try:
        if 'microsoft' not in Path('/proc/sys/kernel/osrelease').read_text().lower():
            return None
    except OSError:
        return None
    return shutil.which('explorer.exe')


def reveal(path: Path):
    if sys.platform == 'darwin':
        subprocess.Popen(['open', '-R', str(path)])
    elif sys.platform == 'win32':
        subprocess.Popen(['explorer', '/select,', str(path)])
    elif explorer := wsl_explorer():
        windows_path = subprocess.run(['wslpath', '-w', str(path)], capture_output=True, text=True, check=True).stdout.strip()
        # Explorer exits with status 1 even when it shows the file, so its status says nothing.
        subprocess.Popen([explorer, '/select,', windows_path])
    elif shutil.which('xdg-open'):
        opener = subprocess.Popen(['xdg-open', str(path.parent)])
        try:
            failed = opener.wait(OPENER_SECONDS) != 0
        except subprocess.TimeoutExpired:
            failed = False
        if failed:
            raise ValueError('xdg-open found no app to show the folder in.')
    else:
        raise ValueError('Showing the folder needs xdg-open. On Ubuntu: sudo apt update && sudo apt install xdg-utils')


def open_browser(url: str):
    """Open url in the default browser, or say to open it by hand when there is none."""
    if explorer := wsl_explorer():
        # Python's own search ends in xdg-open, which opens nothing under WSL.
        subprocess.Popen([explorer, url])
    elif not webbrowser.open(url):
        print(f'No web browser was found. Open {url} in one.', flush=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    @property
    def app(self) -> App:
        return self.server.app

    def allowed(self, path):
        """Whether the request comes from this app's own page, or from a program rather than a page. The exact Host
        turns away DNS rebinding, and Origin and Sec-Fetch-Site turn away every other page, even on another local port.
        A link on another page may still open the app's page, which can't be framed."""
        hosts = [f'{host}:{self.server.server_port}' for host in HOSTS]
        origin = self.headers.get('Origin')
        opened = self.headers.get('Sec-Fetch-Dest') == 'document' and not path.startswith('/api/')
        return (self.headers.get('Host') in hosts and (opened or self.headers.get('Sec-Fetch-Site', 'none') in ('same-origin', 'none'))
                and (origin is None or origin in [f'http://{host}' for host in hosts]))

    def accepted(self, path):
        """Whether a POST has a type that a form can't send, so another page can't send one without asking first."""
        media = self.headers.get('Content-Type', '').split(';')[0].strip().lower()
        if path == '/api/search/image':
            return media.startswith('image/') or media == 'application/octet-stream'
        return media == 'application/json'

    def json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        super().end_headers()

    def body(self, limit):
        try:
            size = int(self.headers.get('Content-Length', 0))
        except ValueError:
            size = -1
        if size <= 0 or size > limit:
            raise ValueError('Choose an image smaller than 20 MB.' if limit == UPLOAD_LIMIT else 'The request was empty or too large.')
        return self.rfile.read(size)

    def form(self):
        try:
            data = json.loads(self.body(FORM_LIMIT))
        except ValueError:
            raise ValueError('The request could not be read.') from None
        if not isinstance(data, dict):
            raise ValueError('The request could not be read.')
        return data

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, post):
        url = urlparse(self.path)
        if not self.allowed(url.path):
            logging.warning('Refused %s %s from Host %s, Origin %s, Sec-Fetch-Site %s', self.command, url.path,
                            self.headers.get('Host'), self.headers.get('Origin'), self.headers.get('Sec-Fetch-Site'))
            self.json({'error': 'This app is available only on this computer.'}, 403)
            return
        if post and not self.accepted(url.path):
            self.json({'error': 'The request could not be read.'}, 415)
            return
        params = {key: values[0] for key, values in parse_qs(url.query).items()}
        route = (url.path, post)
        try:
            if route == ('/api/status', False):
                self.json(self.app.status())
            elif route == ('/api/people', False):
                self.json(self.app.current().people.status())
            elif route == ('/api/people', True):
                with self.app._lock:
                    self.json(self.app.current().people.update(self.form()))
            elif route == ('/api/people/suggestions', False):
                self.json(self.app.current().people.suggestions(params.get('person', '')))
            elif route == ('/api/people/members', False):
                self.json(self.app.current().people.members(params.get('person', '')))
            elif re.fullmatch(r'/api/people/face/[a-f0-9]{24}', url.path) and not post:
                crop = self.app.current().people.crop(url.path.rsplit('/', 1)[1])
                if crop is None:
                    self.json({'error': 'Face unavailable.'}, 404)
                else:
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/webp')
                    self.send_header('Content-Length', str(len(crop)))
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    self.wfile.write(crop)
            elif route == ('/api/diagnostics', False):
                self.json({'report': report(self.app, f'{APP["name"]} {APP["version"]}')})
            elif route == ('/api/updates', False):
                self.json(self.app.updates.status())
            elif route == ('/api/login', False):
                self.json(self.app.login.status())
            elif route == ('/api/login', True):
                self.json(self.app.login.update(self.form()))
            elif route == ('/api/updates', True):
                self.app.updates.turn(self.form().get('enabled') is True)
                self.json(self.app.updates.status())
            elif route == ('/api/workspace', True):
                self.app.open_many(self.form().get('paths'))
                self.json(self.app.status())
            elif route == ('/api/folder', True):
                self.app.open(self.form().get('path'))
                self.json(self.app.status())
            elif route == ('/api/workspace/choose', True):
                chosen = self.app.choose()
                if chosen:
                    self.app.open_many([str(root) for root in self.app.current().roots] + [chosen])
                self.json({**self.app.status(), 'cancelled': not chosen})
            elif route == ('/api/folder/choose', True):
                chosen = self.app.choose()
                if chosen:
                    self.app.open(chosen)
                self.json({**self.app.status(), 'cancelled': not chosen})
            elif route == ('/api/window/front', True):
                if self.app.window:
                    self.app.window.bring_forward()
                self.json({'window': self.app.window is not None})
            elif route == ('/api/folder/forget', True):
                self.app.forget(self.form().get('path'))
                self.json(self.app.status())
            elif route == ('/api/scan', True):
                # Asked for by hand, a scan also tries again what could not be read.
                threading.Thread(target=self.app.current().scan, kwargs={'retry': True}, daemon=True).start()
                self.json({'started': True}, 202)
            elif route == ('/api/search/index', True):
                self.app.prepare()
                self.json({'started': True}, 202)
            elif route == ('/api/indexing', False):
                self.json({**self.app.indexing.status(), 'active_threads': self.app.encoder.cpu_threads})
            elif route == ('/api/indexing', True):
                settings = self.app.indexing.update(self.form())
                if not settings['paused'] and self.app.encoder.downloaded():
                    self.app.prepare()
                self.json({**settings, 'active_threads': self.app.encoder.cpu_threads})
            elif route == ('/api/search/suggestions', False):
                self.json(self.app.current().searches.suggestions(params.get('q', '')))
            elif route == ('/api/searches', False):
                self.json(self.app.current().searches.list())
            elif route == ('/api/trash/review', True):
                with self.app._lock:
                    self.json(self.app.current().duplicates.plan_files(self.form()))
            elif route == ('/api/trash/confirm', True):
                with self.app._lock:
                    self.json(self.app.current().duplicates.execute(self.form()))
            elif route == ('/api/folder/reveal', True):
                library = self.app.current()
                if library.photos:
                    raise ValueError('Use Show in Photos for an Apple Photos image.')
                folder = self.form().get('folder', '')
                if not isinstance(folder, str) or Path(folder).is_absolute() or '..' in Path(folder).parts:
                    raise ValueError('Choose a folder from this workspace.')
                roots = getattr(library.scanner.source, 'roots', {})
                path = roots[folder] if folder in roots else library.scanner.source.file(folder) if folder else library.folder
                path = path.resolve(strict=True)
                if not path.is_dir() or not any(path.is_relative_to(root) for root in library.roots):
                    raise ValueError('Choose a folder from this workspace.')
                reveal(path)
                self.json({'revealed': True})
            elif route == ('/api/searches', True):
                with self.app._lock:
                    self.json(self.app.current().searches.update(self.form()))
            elif route == ('/api/duplicates', False):
                self.json(self.app.current().duplicates.list(params))
            elif route == ('/api/duplicates/history', False):
                self.json(self.app.current().duplicates.history())
            elif route == ('/api/duplicates/plan', True):
                with self.app._lock:
                    self.json(self.app.current().duplicates.plan(self.form()))
            elif route == ('/api/duplicates/trash', True):
                with self.app._lock:
                    self.json(self.app.current().duplicates.execute(self.form()))
            elif route == ('/api/images', False):
                self.json(self.app.current().pictures(params))
            elif route == ('/api/search/image', True):
                library = self.app.current()
                self.json(library.pictures(params, self.body(UPLOAD_LIMIT)))
            elif route == ('/api/timeline', False):
                self.json(self.app.current().timeline(params))
            elif route == ('/api/facets', False):
                self.json(self.app.current().facets())
            elif route == ('/api/layout', False):
                self.json(self.app.current().layout.status())
            elif route == ('/api/map', False):
                self.json(self.app.current().map(params))
            elif re.fullmatch(r'/api/atlas/\d+', url.path) and not post:
                self.file(self.app.current().atlas.sheet_path(int(url.path.rsplit('/', 1)[1])))
            elif url.path.startswith('/api/images/'):
                self.image(url.path.strip('/').split('/')[2:], params, post)
            elif url.path.startswith('/api/') or post:
                self.json({'error': 'Not found.'}, 404)
            else:
                path = (ROOT / 'dist' / url.path.lstrip('/')).resolve()
                if not path.is_relative_to(ROOT / 'dist'):
                    self.json({'error': 'Not found.'}, 404)
                elif path.is_file():
                    self.file(path, cache='no-cache')
                else:
                    self.file(ROOT / 'dist/index.html', cache='no-cache')
        # The page went away mid-response.
        except ConnectionError:
            pass
        except (ValueError, RuntimeError) as error:
            self.json({'error': str(error)}, 400)
        except Exception:
            logging.exception('Request failed: %s', url.path)
            self.json({'error': 'The request could not be completed. Retry, or rescan the folder.'}, 500)

    def image(self, parts, params, post):
        if not parts or not IMAGE_ID.fullmatch(parts[0]):
            self.json({'error': 'Image not found.'}, 404)
            return
        library, image_id = self.app.current(), parts[0]
        action = parts[1] if len(parts) == 2 else None
        if action == 'thumbnail' and not post:
            self.file(library.thumbnail(image_id), mime='image/webp')
            return
        details = library.details(image_id)
        if not details:
            self.json({'error': 'This image is no longer in the folder. Rescan to refresh.'}, 404)
            return
        if len(parts) == 1 and not post:
            self.json(details)
        elif action == 'reveal' and post:
            if library.photos:
                photos.show(library.path(image_id, self.form().get('path')) or '')
                self.json({'revealed': True})
                return
            path = library.original(image_id, self.form().get('path'))
            if not path or not path.exists():
                raise ValueError('This file is no longer there. Rescan to refresh.')
            reveal(path)
            self.json({'revealed': True})
        elif action == 'display' and not post:
            path = library.display(image_id)
            self.file(path, mime=details['mime'] if not details['preview'] else 'image/jpeg')
        elif action == 'original' and not post:
            path = library.original(image_id, params.get('path'))
            self.file(path, mime=details['mime'], download=params.get('download') == '1')
        else:
            self.json({'error': 'Not found.'}, 404)

    def file(self, path, mime=None, download=False, cache=IMMUTABLE):
        if not path or not path.is_file():
            self.json({'error': 'This image is no longer available. Rescan the folder to refresh.'}, 404)
            return
        self.send_response(200)
        self.send_header('Content-Type', mime or mimetypes.guess_type(path)[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(path.stat().st_size))
        self.send_header('Cache-Control', cache)
        if download:
            fallback = re.sub(r'[^A-Za-z0-9._-]', '_', path.name)
            self.send_header('Content-Disposition', f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(path.name)}")
        self.end_headers()
        with path.open('rb') as stream:
            while chunk := stream.read(256 * 1024):
                self.wfile.write(chunk)


class Server(ThreadingHTTPServer):
    # On Windows, SO_REUSEADDR lets a second program bind a port that is taken, so a clash would go unnoticed.
    allow_reuse_address = sys.platform != 'win32'


def running(url: str):
    """Whether this app already answers at url."""
    try:
        with urllib.request.urlopen(f'{url}/api/status', timeout=1) as response:
            return json.load(response).get('app') == APP['name']
    except (OSError, ValueError):
        return False


def hand_over(url: str, folder: str | None):
    """Point an already running server at a folder. Returns an error message, or None."""
    if not folder:
        return None
    request = urllib.request.Request(f'{url}/api/folder', json.dumps({'path': folder}).encode(), {'Content-Type': 'application/json'})
    try:
        urllib.request.urlopen(request, timeout=10).close()
    except urllib.error.HTTPError as error:
        return json.load(error).get('error', 'The folder could not be opened.')
    return None


def bring_forward(url: str) -> bool:
    """Ask an already running server to bring its window to the front. Returns whether it has a window."""
    request = urllib.request.Request(f'{url}/api/window/front', b'{}', {'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response).get('window') is True
    except (OSError, ValueError):
        return False


def arguments(argv=None):
    parser = argparse.ArgumentParser(prog=APP['slug'], description='Browse and search the images in a folder.')
    parser.add_argument('--version', action='version', version=f'{APP["name"]} {APP["version"]}')
    parser.add_argument('folder', nargs='?', help='folder to show; defaults to the last one opened')
    parser.add_argument('--port', type=int, default=APP['port'])
    parser.add_argument('--data-dir', type=Path, default=default_data_dir())
    parser.add_argument('--no-watch', action='store_true', help='scan only on request, not every minute')
    # The launcher passes --window first, so a --browser after it wins.
    parser.add_argument('--window', dest='show', action='store_const', const='window', help='open in its own window')
    parser.add_argument('--browser', dest='show', action='store_const', const='browser', help='open in the browser instead')
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    logging.basicConfig(level=logging.WARNING, format='%(levelname)s %(name)s: %(message)s')
    logging.getLogger().addHandler(LAST_ERROR)
    url = f'http://127.0.0.1:{args.port}'
    folder = str(Path(args.folder).expanduser().absolute()) if args.folder else None

    def join_running():
        """Hand the folder to a copy of this app that already answers at url. Returns whether there was one."""
        if not running(url):
            return False
        if error := hand_over(url, folder):
            sys.exit(error)
        print(f'{APP["name"]} is already running at {url}', flush=True)
        if args.show == 'browser' or args.show == 'window' and not bring_forward(url):
            open_browser(url)
        return True

    if join_running():
        return
    if args.show == 'window':
        become_app(APP['name'])
    # The port stays fixed, since a second launch and the page's saved settings find the app by it.
    try:
        server = Server(('127.0.0.1', args.port), Handler)
    except OSError as error:
        # Another launch may have started the server since the check above.
        for _ in range(25 if error.errno == errno.EADDRINUSE else 1):
            if join_running():
                return
            time.sleep(0.2)
        if error.errno in (errno.EACCES, getattr(errno, 'WSAEACCES', errno.EACCES)):
            # Windows reserves port ranges for Hyper-V and WSL, and other systems keep ports below 1024 for root.
            reserved = ' See the reserved ranges with: netsh int ipv4 show excludedportrange protocol=tcp' if sys.platform == 'win32' else ''
            sys.exit(f'Port {args.port} is reserved by the system. Start {APP["name"]} on another port with --port.{reserved}')
        sys.exit(f'Port {args.port} is used by another program. Quit that program, or start {APP["name"]} on another port with --port.')
    app = None
    serving = None
    stopped = threading.Event()
    previous_term = signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        if args.show == 'window' and (reason := unavailable()):
            if os.environ.get('ORCHARD_APP'):
                sys.exit(f'Orchard cannot open its native window: {reason}. Reinstall the window dependencies with Python 3.13, then relaunch.')
            print(f'{APP["name"]} is opening in the browser, because {reason}', flush=True)
            args.show = 'browser'
        app = server.app = App(args.data_dir)
        try:
            if folder:
                app.open(folder)
            else:
                app.restore()
        except ValueError as error:
            sys.exit(str(error))
        if not args.no_watch:
            def watch():
                changes = FolderChanges()
                next_scan = time.monotonic() + WATCH_SECONDS
                pause = 1
                while not stopped.wait(pause):
                    library = app.library
                    if not library or library.closed.is_set() or library.scan_lock.locked():
                        continue
                    started = time.monotonic()
                    changed = changes.changed(library)
                    probe_seconds = time.monotonic() - started
                    if changed or started >= next_scan:
                        library.scan(retry=True)
                        next_scan = time.monotonic() + max(WATCH_SECONDS, WATCH_LISTING_FACTOR * library.stats.get('listed_seconds', 0))
                    # Bound metadata-probe overhead on large or slow folder trees.
                    pause = max(1, probe_seconds * 50)
            threading.Thread(target=watch, daemon=True).start()
        if app.encoder.downloaded():
            # Load the model before the first search, then index.
            app.prepare()
        print(f'{APP["name"]} is running at {url}', flush=True)
        if args.show == 'window':
            # The window runs on the main thread, as macOS requires, and closing it quits.
            app.window = Window(APP['name'], url)
            serving = threading.Thread(target=server.serve_forever, daemon=True)
            serving.start()
            try:
                app.window.run()
            except KeyboardInterrupt:
                pass
            return
        if args.show == 'browser':
            threading.Timer(0.3, lambda: open_browser(url)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    finally:
        stopped.set()
        if serving is not None:
            server.shutdown()
            serving.join()
        server.server_close()
        if app is not None:
            app.close()
        signal.signal(signal.SIGTERM, previous_term)


if __name__ == '__main__':
    main()

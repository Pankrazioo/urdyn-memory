"""`urdyn serve`: Brains for remote AI apps, over MCP Streamable HTTP with sign-in.

    urdyn serve password                     # once: the password that approves apps
    urdyn serve --brain ~/brains/bakery --public-url https://pc.example.ts.net
    urdyn serve list                         # connected apps and tokens
    urdyn serve revoke ID                    # disconnect one
    urdyn serve token hermes --brain bakery # a fixed token, for clients that send a header

Each Brain gets the endpoint PUBLIC-URL/NAME/mcp (NAME is the Brain's folder
name, or the one given as NAME=DIR). Add that URL as a connector in ChatGPT
(developer mode) or in Claude (Customize > Connectors); the app signs in with
OAuth on a page that shows which app asks for which Brain and asks for your
Urdyn password.

The server listens on 127.0.0.1. The public HTTPS address comes from a tunnel
or a reverse proxy that you run (Tailscale Funnel, Cloudflare Tunnel, Caddy):
ChatGPT and Claude connect from their own servers, not from your device.

What an app can do is decided here, not by the app: the Brain, the project its
memories belong to, read-only or read-write. Memories it writes are signed with
the app's name (chatgpt, claude), never with yours. What the app reads leaves
this computer for the app's provider: serve only Brains you are willing to share
with it.
"""
import argparse
import getpass
import json
import re
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .._errors import UrdynError
from . import oauth
from .bridge import MAX_INPUT, MAX_OUTPUT, PROTOCOLS, Broker, encode, parse
from .bridge_stdio import BUDGET, StdioBroker, grant_for

DEFAULT_PORT = 8765
MAX_SESSIONS = 32
SESSION_IDLE_SECONDS = 3600
MAX_FORM_BYTES = 16384
MAX_WORKERS = 32
APP_ORIGINS = ('https://chatgpt.com', 'https://claude.ai')
_NAME = re.compile(r'[a-z0-9][a-z0-9-]{0,39}')
_LOOPBACK = ('127.0.0.1', 'localhost', '[::1]')


def _version():
    try:
        from importlib.metadata import version
        return version('urdyn-memory')
    except Exception:
        return '0'


class RemoteBroker(StdioBroker):
    """The bridge for one remote session: a chat app gets the usage guidance up front."""

    SERVER_INFO = {'name': 'urdyn', 'title': 'Urdyn', 'version': _version()}

    def instructions(self):
        text = ("Urdyn is the user's long-term memory: this Brain holds their notes and documents and what earlier "
                "AI sessions recorded. Before answering about the user's work, people, places, decisions or earlier "
                "conversations, call memory_search with the user's own words; memory_overview maps the Brain at the "
                "start of a conversation. Answer with the specifics returned and say which memory or file they "
                "come from.")
        if 'write' in self.grant.operations:
            text += (" When the user asks you to remember something, or a decision, result, correction or task "
                     "comes up, save it with memory_write; to change a memory, pass its memory_id as "
                     "expected_revision.")
        return text + ' ' + Broker.INSTRUCTIONS


def public_origin(url):
    """The canonical origin apps use: https://host[:port], no path and no trailing slash."""
    parts = urlsplit((url or '').strip())
    if (parts.scheme not in ('https', 'http') or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment or parts.path not in ('', '/')):
        raise ValueError('the public URL must be an origin such as https://pc.example.ts.net, without a path')
    if parts.scheme == 'http' and parts.hostname not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('the public URL must use https (http only for localhost)')
    return f'{parts.scheme}://{parts.netloc.lower()}'


class Served:
    """One Brain and the endpoint name it is served under."""

    def __init__(self, name, brain, profile=None, budget=BUDGET):
        if not _NAME.fullmatch(name):
            raise ValueError(f'Brain name {name!r}: use 1-40 lowercase letters, digits and dashes')
        self.name, self.brain, self.profile, self.budget = name, brain, profile, budget


def brain_name(directory):
    return re.sub(r'[^a-z0-9]+', '-', Path(directory).resolve().name.lower()).strip('-')[:40] or 'brain'


class _Session:
    __slots__ = ('broker', 'connection_id', 'scopes', 'brain', 'last_seen', 'lock')

    def __init__(self, broker, access, brain):
        self.broker, self.connection_id, self.scopes, self.brain = broker, access.connection_id, access.scopes, brain
        self.last_seen = time.monotonic()
        self.lock = threading.Lock()


class _Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


class RemoteServer:
    """Routes HTTP requests: discovery and OAuth endpoints, one MCP endpoint per Brain."""

    def __init__(self, served, public_url=None, *, store=None, read_only=False, allowed_origins=(),
                 metadata_documents=True, owner=None, fetch=None, log=None):
        if not served:
            raise ValueError('serve at least one Brain')
        names = [s.name for s in served]
        if len(set(names)) != len(names):
            raise ValueError('two Brains have the same name: give one a name with NAME=DIR')
        self.brains = {s.name: s for s in served}
        self.read_only = read_only
        self.owner = owner or getpass.getuser() or 'owner'
        self.store = store or oauth.Store(oauth.Store.default_path())
        self.log = log
        self._options = dict(allowed_origins=tuple(o.rstrip('/').lower() for o in allowed_origins),
                             metadata_documents=metadata_documents, fetch=fetch)
        self._sessions = {}
        self._lock = threading.Lock()
        self._http = None
        self.public = self.auth = None
        self.hosts, self.origins = set(), set()
        if public_url:
            self._configure(public_origin(public_url))

    def _configure(self, public):
        """Fix the public origin: the OAuth issuer and every resource URL derive from it."""
        self.public = public
        self.auth = oauth.AuthorizationServer(
            self.store, public, {self.resource(n): n for n in self.brains}, owner=self.owner,
            read_only=self.read_only, metadata_documents=self._options['metadata_documents'],
            fetch=self._options['fetch'])
        self.origins = {public, *APP_ORIGINS, *self._options['allowed_origins']}
        parts = urlsplit(public)
        self.hosts |= {parts.netloc}
        if parts.port is None:  # a Host header may also spell out the default port
            self.hosts.add(f"{parts.netloc}:{443 if parts.scheme == 'https' else 80}")

    def resource(self, name):
        return f'{self.public}/{name}/mcp'

    # -- requests

    def handle(self, method, target, headers, read_body):
        """One request: (status, headers, body)."""
        parts = urlsplit(target)
        path = parts.path
        host = (headers.get('Host') or '').lower()
        if host not in self.hosts:
            return self._text(421, 'This server does not answer for that host name.\n')
        origin = headers.get('Origin')
        if origin is not None and origin.lower() not in self.origins and not (
                origin == 'null' and path == '/oauth/authorize') and not self._loopback_origin(origin):
            return self._json(403, dict(jsonrpc='2.0', id=None, error=dict(code=-32600, message='Forbidden origin')))
        try:
            if path in ('', '/') and method == 'GET':
                return self._text(200, 'Urdyn MCP server. Add PUBLIC-URL/NAME/mcp as a connector.\n')
            if path == '/healthz' and method == 'GET':
                return self._text(200, 'ok\n')
            if path == '/.well-known/oauth-authorization-server' and method == 'GET':
                return self._json(200, self.auth.metadata())
            if path.startswith('/.well-known/oauth-protected-resource'):
                return self._resource_metadata(method, path)
            if path == '/oauth/authorize':
                return self._authorize(method, parts.query, headers, read_body)
            if path == '/oauth/token' and method == 'POST':
                return self._oauth_json(lambda: self.auth.token(self._form(headers, read_body)))
            if path == '/oauth/register' and method == 'POST':
                return self._oauth_json(lambda: self.auth.register(self._json_body(headers, read_body)), 201)
            if path == '/oauth/revoke' and method == 'POST':
                return self._oauth_json(lambda: self.auth.revoke(self._form(headers, read_body)) or {})
            match = re.fullmatch(r'/([a-z0-9][a-z0-9-]{0,39})/mcp/?', path)
            if match and match.group(1) in self.brains:
                return self._mcp(method, match.group(1), headers, read_body)
            if path.startswith('/oauth/'):
                return self._text(405, 'Method not allowed.\n', {'Allow': 'GET, POST' if path.endswith('authorize') else 'POST'})
            return self._text(404, 'Not found.\n')
        except _Problem as problem:
            return self._text(problem.status, problem.message + '\n')

    def _loopback_origin(self, origin):
        parts = urlsplit(origin)
        return parts.scheme in ('http', 'https') and parts.hostname in ('localhost', '127.0.0.1', '::1')

    # -- responses

    @staticmethod
    def _text(status, text, extra=None):
        return status, {'Content-Type': 'text/plain; charset=utf-8', **(extra or {})}, text.encode('utf-8')

    @staticmethod
    def _json(status, value, extra=None):
        body = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        return status, {'Content-Type': 'application/json', 'Cache-Control': 'no-store', **(extra or {})}, body

    @staticmethod
    def _html(status, page):
        return status, {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store',
                        'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; "
                                                   "frame-ancestors 'none'; base-uri 'none'",
                        'X-Frame-Options': 'DENY', 'Referrer-Policy': 'same-origin'}, page.encode('utf-8')

    def _oauth_json(self, action, status=200):
        try:
            return self._json(status, action(), {'Pragma': 'no-cache'})
        except oauth.OAuthError as error:
            return self._json(401 if error.error == 'invalid_client' else error.status, error.payload(),
                              {'Pragma': 'no-cache'})

    # -- request bodies

    @staticmethod
    def _media_type(headers):
        return (headers.get('Content-Type') or '').split(';', 1)[0].strip().lower()

    def _form(self, headers, read_body):
        if self._media_type(headers) != 'application/x-www-form-urlencoded':
            raise oauth.OAuthError('invalid_request', 'send application/x-www-form-urlencoded')
        try:
            text = read_body(MAX_FORM_BYTES).decode('utf-8')
            return parse_qs(text, keep_blank_values=True, max_num_fields=32)
        except (UnicodeError, ValueError):
            raise oauth.OAuthError('invalid_request', 'the form cannot be read') from None

    def _json_body(self, headers, read_body):
        if self._media_type(headers) != 'application/json':
            raise oauth.OAuthError('invalid_client_metadata', 'send application/json')
        try:
            return parse(read_body(MAX_FORM_BYTES))
        except (ValueError, UnicodeError, RecursionError):
            raise oauth.OAuthError('invalid_client_metadata', 'the registration is not valid JSON') from None

    # -- discovery and consent

    def _resource_metadata(self, method, path):
        suffix = path[len('/.well-known/oauth-protected-resource'):]
        if suffix:
            resource = self.public + suffix.rstrip('/')
        else:  # the root document only names a Brain when there is one
            resource = next(iter(self.auth.resources)) if len(self.auth.resources) == 1 else None
        if method != 'GET' or resource not in self.auth.resources:
            return self._text(404, 'Not found.\n')
        return self._json(200, self.auth.resource_metadata(resource))

    def _authorize(self, method, query, headers, read_body):
        lang = oauth.language(headers.get('Accept-Language'))
        if method == 'GET':
            try:
                request_id, pending = self.auth.begin(parse_qs(query, keep_blank_values=True, max_num_fields=32))
            except oauth.Redirect as redirect:
                return 302, {'Location': redirect.location, 'Cache-Control': 'no-store'}, b''
            except (oauth.OAuthError, ValueError) as error:
                description = error.description if isinstance(error, oauth.OAuthError) else 'invalid request'
                return self._html(400, oauth.error_page(description, lang))
            return self._html(200, self._consent(request_id, pending, lang))
        if method != 'POST':
            return self._text(405, 'Method not allowed.\n', {'Allow': 'GET, POST'})
        try:
            form = self._form(headers, read_body)
        except oauth.OAuthError as error:
            return self._html(400, oauth.error_page(error.description, lang))
        value = {k: v[0] if v else '' for k, v in form.items()}
        request_id = value.get('request', '')
        try:
            location = self.auth.decide(request_id, approve=value.get('decision') == 'approve',
                                        password=value.get('password', ''), allow_write=value.get('write') == '1')
        except oauth.PasswordRefused as refusal:
            pending = self.auth.pending(request_id)
            if pending is None:
                return self._html(400, oauth.error_page(oauth._TEXT[lang]['expired'], lang))
            return self._html(200, self._consent(request_id, pending, lang, oauth.password_problem(refusal, lang)))
        except oauth.OAuthError as error:
            return self._html(400, oauth.error_page(error.description, lang))
        return 303, {'Location': location, 'Cache-Control': 'no-store'}, b''

    def _consent(self, request_id, pending, lang, problem=None):
        brain = self.auth.resources[pending['resource']]
        author = oauth.principal_for(pending['client']['name'], self.owner)
        return oauth.consent_page(request_id, pending, brain, author, lang, problem)

    # -- MCP

    def _challenge(self, name, presented):
        metadata = f'{self.public}/.well-known/oauth-protected-resource/{name}/mcp'
        value = f'Bearer resource_metadata="{metadata}", scope="{" ".join(self.auth.scopes())}"'
        if presented:
            value += ', error="invalid_token", error_description="The token is missing, expired, revoked or for another Brain"'
        return self._json(401, dict(error='invalid_token' if presented else 'unauthorized',
                                    error_description='Sign in: this Brain needs an access token'),
                          {'WWW-Authenticate': value})

    @staticmethod
    def _rpc_error(status, code, message, identity=None):
        body = json.dumps(dict(jsonrpc='2.0', id=identity, error=dict(code=code, message=message))).encode('utf-8')
        return status, {'Content-Type': 'application/json'}, body

    def _mcp(self, method, name, headers, read_body):
        scheme, _, token = (headers.get('Authorization') or '').partition(' ')
        access = self.auth.authenticate(token.strip(), self.resource(name)) if scheme.lower() == 'bearer' else None
        if access is None:
            return self._challenge(name, bool(headers.get('Authorization')))
        if method == 'GET':  # no server-initiated stream on this endpoint
            return self._text(405, 'Method not allowed.\n', {'Allow': 'POST, DELETE'})
        if method == 'DELETE':
            session_id = headers.get('Mcp-Session-Id')
            if self._session(session_id, access, name) is None:
                return self._rpc_error(404, -32600, 'Session not found')
            self._close_session(session_id)
            return 204, {}, b''
        if method != 'POST':
            return self._text(405, 'Method not allowed.\n', {'Allow': 'POST, DELETE'})
        if self._media_type(headers) != 'application/json':
            return self._rpc_error(415, -32600, 'Content-Type must be application/json')
        try:
            message = parse(read_body(MAX_INPUT))
        except (ValueError, UnicodeError, RecursionError):
            return self._rpc_error(400, -32700, 'Parse error')
        if not isinstance(message, dict):
            return self._rpc_error(400, -32600, 'Send one JSON-RPC message per request; batches are not supported')
        if 'method' not in message or 'id' not in message:
            return 202, {}, b''  # a notification or a response: accepted, nothing to answer
        if message.get('method') == 'initialize':
            return self._initialize(message, access, name)
        session_id = headers.get('Mcp-Session-Id')
        if not session_id:
            # Also what a client of a later protocol revision gets: it then falls back to initialize.
            return self._rpc_error(400, -32600, 'Bad Request: initialize first, then send the Mcp-Session-Id header')
        session = self._session(session_id, access, name)
        if session is None:
            return self._rpc_error(404, -32600, 'Session not found: initialize again')
        version = headers.get('MCP-Protocol-Version')
        if version is not None and version not in PROTOCOLS:
            return self._rpc_error(400, -32600, 'Unsupported MCP-Protocol-Version')
        with session.lock:
            response, _ = session.broker.rpc(message, True)
        return self._rpc_response(response)

    def _rpc_response(self, response):
        wire = encode(response)
        if len(wire) > MAX_OUTPUT:
            wire = encode(Broker._error(response.get('id'), -32603, 'Response exceeds bridge limit'))
        return 200, {'Content-Type': 'application/json'}, wire

    def _initialize(self, message, access, name):
        served = self.brains[name]
        write = oauth.SCOPE_WRITE in access.scopes and not self.read_only
        grant = grant_for(served.brain, agent=access.principal, write=write, profile=served.profile,
                          budget=served.budget)
        broker = RemoteBroker(grant)
        response, initialized = broker.rpc(message, False)
        if not initialized or 'error' in response:
            broker.close()
            return self._rpc_response(response)
        session_id = secrets.token_urlsafe(24)
        with self._lock:
            self._expire_sessions()
            while len(self._sessions) >= MAX_SESSIONS:
                oldest = min(self._sessions, key=lambda k: self._sessions[k].last_seen)
                self._sessions.pop(oldest).broker.close()
            self._sessions[session_id] = _Session(broker, access, name)
        status, headers, body = self._rpc_response(response)
        return status, {**headers, 'Mcp-Session-Id': session_id}, body

    def _session(self, session_id, access, name):
        with self._lock:
            session = self._sessions.get(session_id) if isinstance(session_id, str) else None
            if (session is None or session.connection_id != access.connection_id or session.brain != name
                    or session.scopes != access.scopes):
                return None
            session.last_seen = time.monotonic()
            return session

    def _close_session(self, session_id):
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is not None:
            session.broker.close()

    def _expire_sessions(self):
        limit = time.monotonic() - SESSION_IDLE_SECONDS
        for key in [k for k, s in self._sessions.items() if s.last_seen < limit]:
            self._sessions.pop(key).broker.close()

    # -- lifecycle

    def bind(self, host='127.0.0.1', port=DEFAULT_PORT):
        """Open the listening socket; returns the port (pass 0 for any free one).

        Without a public URL the server is for this computer only, at
        http://127.0.0.1:PORT (Claude Code and other local HTTP clients).
        """
        if self.public is None and host not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('give --public-url (the HTTPS address of your tunnel or proxy) to listen beyond '
                             'this computer')
        self._http = _HTTPServer((host, port), self)
        bound = self._http.server_address[1]
        if self.public is None:
            self._configure(f'http://127.0.0.1:{bound}')
        self.hosts |= {f'{h}:{bound}' for h in _LOOPBACK}
        return bound

    def serve_forever(self):
        try:
            self._http.serve_forever(poll_interval=0.5)
        finally:
            self._finish()

    def start(self):
        """Serve on a background thread (tests, embedding); stop with close()."""
        self._thread = threading.Thread(target=self._http.serve_forever, kwargs=dict(poll_interval=0.1),
                                        daemon=True)
        self._thread.start()

    def close(self):
        """Stop a server started with start(), and end its sessions."""
        thread = getattr(self, '_thread', None)
        if self._http is not None and thread is not None:
            self._http.shutdown()
            thread.join(timeout=5)
        self._finish()

    def _finish(self):
        if self._http is not None:
            self._http.server_close()
            self._http = None
        with self._lock:
            sessions, self._sessions = list(self._sessions.values()), {}
        for session in sessions:
            session.broker.close()

    def record(self, method, path, status, started):
        if self.log is not None:
            stamp = time.strftime('%Y-%m-%d %H:%M:%S')
            print(f'{stamp} {method} {urlsplit(path).path[:80]} {status} {int((time.monotonic() - started) * 1000)}ms',
                  file=self.log, flush=True)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    # Seconds a connection may stay silent (while sending a request or idle
    # between two): a client that trickles bytes holds one of MAX_WORKERS slots
    # for at most this long per byte. Requests and answers here are small.
    timeout = 20

    def version_string(self):
        return 'urdyn'

    def do_GET(self):
        self._dispatch('GET')

    def do_POST(self):
        self._dispatch('POST')

    def do_DELETE(self):
        self._dispatch('DELETE')

    def do_PUT(self):
        self._dispatch('PUT')

    def do_PATCH(self):
        self._dispatch('PATCH')

    def do_OPTIONS(self):
        self._dispatch('OPTIONS')

    def log_message(self, format, *args):
        pass  # requests are recorded by RemoteServer.record, without query strings

    def _read_body(self, limit):
        if 'chunked' in (self.headers.get('Transfer-Encoding') or '').lower():
            self.close_connection = True
            raise _Problem(411, 'Send the body with a Content-Length.')
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            length = -1
        if length < 0:
            self.close_connection = True
            raise _Problem(400, 'Invalid Content-Length.')
        if length > limit:
            self.close_connection = True
            raise _Problem(413, 'The request body is too large.')
        return self.rfile.read(length)

    def _dispatch(self, method):
        app, started = self.server.app, time.monotonic()
        try:
            status, headers, body = app.handle(method, self.path, self.headers, self._read_body)
        except Exception:  # never forward internal errors
            self.close_connection = True
            status, headers, body = 500, {'Content-Type': 'text/plain; charset=utf-8'}, b'Internal error.\n'
        self.send_response(status)
        headers = {'X-Content-Type-Options': 'nosniff', **headers}
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Content-Length', str(len(body)))
        if self.close_connection:
            self.send_header('Connection', 'close')
        self.end_headers()
        if body:
            self.wfile.write(body)
        app.record(method, self.path, status, started)


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, app):
        self.app = app
        self.address_family = socket.AF_INET6 if ':' in address[0] else socket.AF_INET
        self.slots = threading.BoundedSemaphore(MAX_WORKERS)
        super().__init__(address, _Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            try:
                request.sendall(b'HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
            except OSError:
                pass
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # A client that hangs up is routine; anything else gets one line, never a traceback with request data.
        error = sys.exc_info()[1]
        if not isinstance(error, (ConnectionError, TimeoutError)) and self.app.log is not None:
            print(f'urdyn serve: a request failed ({type(error).__name__})', file=self.app.log, flush=True)


# ---------------------------------------------------------------- command line

def _served_from(values, profile, budget):
    from urdyn import Urdyn
    served = []
    for value in values:
        name, sep, directory = value.partition('=')
        if not sep or '/' in name:
            name, directory = None, value
        directory = Path(directory).expanduser()
        served.append(Served(name or brain_name(directory), Urdyn.open(directory), profile, budget))
    return served


def _admin(argv):
    store = oauth.Store(oauth.Store.default_path())
    command, rest = argv[0], argv[1:]
    if command == 'password':
        argparse.ArgumentParser(prog='urdyn serve password',
                                description='Set the password that approves apps on the sign-in page.').parse_args(rest)
        first = getpass.getpass('New Urdyn password: ')
        if getpass.getpass('Repeat it: ') != first:
            print('urdyn serve: the two passwords differ; nothing changed', file=sys.stderr)
            return 2
        oauth.set_password(store, first)
        print('urdyn serve: password set. Connected apps stay connected; revoke them with urdyn serve revoke.')
        return 0
    if command == 'list':
        argparse.ArgumentParser(prog='urdyn serve list', description='Connected apps and tokens.').parse_args(rest)
        rows = oauth.connections(store)
        if not rows:
            print('No connected apps or tokens.')
        for connection_id, c in rows:
            def day(t):
                return time.strftime('%Y-%m-%d %H:%M', time.localtime(t)) if t else '-'
            access = 'read-write' if oauth.SCOPE_WRITE in c['scopes'] else 'read-only'
            source = f" ({c['host']})" if c.get('host') else ''
            print(f"{connection_id}  {'app' if c['kind'] == 'oauth' else 'token'}  {c['name']}{source}  "
                  f"Brain {c.get('brain')}  {access}  signs as {c['principal']}  "
                  f"last used {day(c.get('last_used'))}  expires {day(c.get('expires'))}")
        return 0
    if command == 'revoke':
        parser = argparse.ArgumentParser(prog='urdyn serve revoke', description='Disconnect an app or delete a token.')
        parser.add_argument('id', help='the id shown by urdyn serve list')
        oauth.disconnect(store, parser.parse_args(rest).id)
        print('urdyn serve: disconnected. The app must sign in again to reach the Brain.')
        return 0
    parser = argparse.ArgumentParser(
        prog='urdyn serve token', description='Create a fixed bearer token for one Brain (shown once). For clients '
        'that send an Authorization header instead of signing in, such as an agent on another machine.')
    parser.add_argument('name', help='who uses it; memories it writes are signed with this name')
    parser.add_argument('--brain', required=True, help='name of the served Brain (its endpoint NAME)')
    parser.add_argument('--read-only', action='store_true')
    parser.add_argument('--days', type=int, help='expire after this many days (default: never)')
    args = parser.parse_args(rest)
    if not _NAME.fullmatch(args.brain):
        raise ValueError('--brain takes the endpoint name of a Brain, such as bakery')
    scopes = (oauth.SCOPE_READ,) if args.read_only else oauth.SCOPES
    owner = getpass.getuser() or 'owner'
    token = oauth.create_token(store, args.name, args.brain, scopes, owner, args.days)
    print(f'Authorization: Bearer {token}')
    print('Shown once. It works only on the endpoint /' + args.brain + '/mcp; revoke it with urdyn serve revoke.',
          file=sys.stderr)
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if argv and argv[0] in ('password', 'list', 'revoke', 'token'):
            return _admin(argv)
        parser = argparse.ArgumentParser(prog='urdyn serve', description=__doc__,
                                         formatter_class=argparse.RawDescriptionHelpFormatter)
        parser.add_argument('--brain', action='append', required=True, metavar='[NAME=]DIR',
                            help='a Brain to serve, repeatable; NAME defaults to the folder name')
        parser.add_argument('--public-url',
                            help='the HTTPS origin apps reach this server at, e.g. https://pc.example.ts.net '
                                 '(default: this computer only, http://127.0.0.1:PORT)')
        parser.add_argument('--host', default='127.0.0.1', help='address to listen on (default 127.0.0.1)')
        parser.add_argument('--port', type=int, default=DEFAULT_PORT, help=f'port (default {DEFAULT_PORT})')
        parser.add_argument('--read-only', action='store_true', help='apps can read but not save memories')
        parser.add_argument('--profile', type=Path, help='Motherboard profile (see urdyn motherboard)')
        parser.add_argument('--budget', type=int, default=BUDGET, help='characters per context packet')
        parser.add_argument('--allow-origin', action='append', default=[], metavar='ORIGIN',
                            help='another browser origin allowed to call the server')
        parser.add_argument('--no-metadata-documents', action='store_true',
                            help='do not fetch client metadata documents (apps then register with DCR); for '
                                 'machines that cannot open HTTPS connections directly')
        parser.add_argument('--quiet', action='store_true', help='do not print one line per request')
        args = parser.parse_args(argv)
        if args.profile is not None and not args.profile.is_file():
            raise ValueError('Motherboard profile not found')
        if not 2000 <= args.budget <= 32768:
            raise ValueError('budget must be between 2000 and 32768 characters')
        server = RemoteServer(_served_from(args.brain, args.profile, args.budget), args.public_url,
                              read_only=args.read_only, allowed_origins=args.allow_origin,
                              metadata_documents=not args.no_metadata_documents,
                              log=None if args.quiet else sys.stderr)
        port = server.bind(args.host, args.port)
    except (OSError, ValueError, UrdynError) as error:
        print(f'urdyn serve: {error}', file=sys.stderr)
        return 2
    access = 'read-only' if args.read_only else 'read-write'
    print(f'urdyn serve: listening on {args.host}:{port}; apps reach it at {server.public}', file=sys.stderr)
    for name in server.brains:
        print(f'  {name}: {server.resource(name)}  ({access})', file=sys.stderr)
    if server.store.data().get('password') is None:
        print('  No password is set: apps cannot be approved until you run urdyn serve password.', file=sys.stderr)
    if args.host not in ('127.0.0.1', 'localhost', '::1'):
        print('  Listening beyond this computer: put HTTPS in front of it (a tunnel or a reverse proxy).',
              file=sys.stderr)
    print('Add the URL as a connector in ChatGPT (developer mode) or Claude (Customize > Connectors). '
          'Ctrl-C stops the server.', file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

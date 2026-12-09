"""Sign-in for `urdyn serve`: a single-owner OAuth 2.1 authorization server.

ChatGPT, Claude (web, desktop and mobile) and Claude Code reach a Brain over the
internet only through an MCP server that makes them sign in. This module is that
sign-in, kept as small as the MCP authorization specification allows:

- discovery: protected resource metadata for each Brain (RFC 9728) and
  authorization server metadata (RFC 8414);
- client identity: Client ID Metadata Documents (an HTTPS URL is the
  client_id) and Dynamic Client Registration (RFC 7591);
- the authorization code flow with PKCE S256 only; the `resource` parameter
  (RFC 8707) binds every token to one Brain; every authorization response
  carries `iss` (RFC 9207);
- the owner approves each app on a page that asks for a password only they
  know, stored as a scrypt hash; after five wrong passwords the page refuses
  every attempt for fifteen minutes;
- access tokens last an hour and refresh tokens thirty days; a refresh token
  is replaced at each use, and presenting a replaced one again closes the
  whole connection (one of the two copies was stolen);
- named static tokens, for clients that send a fixed Authorization header.

Tokens are random; only their SHA-256 is stored, in a 0600 file. Every client
is public, none holds a secret: PKCE is what ties a code to the app that asked
for it, so client assertions and secrets sent to the token endpoint are ignored.
"""
import base64
import contextlib
import hashlib
import hmac
import html
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import threading
import time
from urllib.parse import urlencode, urlsplit

try:
    import fcntl
except ImportError:  # Windows: one process at a time changes the state
    fcntl = None

SCOPE_READ = 'urdyn.read'
SCOPE_WRITE = 'urdyn.write'
SCOPES = (SCOPE_READ, SCOPE_WRITE)
ACCESS_SECONDS = 3600
REFRESH_SECONDS = 30 * 86400
CODE_SECONDS = 300
REQUEST_SECONDS = 900
PENDING_REQUESTS = 64
MAX_CLIENTS = 64
MAX_CONNECTIONS = 64
PASSWORD_MIN_CHARS = 10
LOCK_AFTER_FAILURES = 5
LOCK_SECONDS = 900
TOUCH_SECONDS = 600
STATE_VERSION = 1
DOCUMENT_MAX_BYTES = 32768
DOCUMENT_SECONDS = 3600
DOCUMENT_TIMEOUT = 5.0
NAME_CHARS = 64
_PKCE = re.compile(r'[A-Za-z0-9._~-]{43,128}')
_SCRYPT = dict(n=1 << 15, r=8, p=1)
_SCRYPT_MAXMEM = 64 << 20
_LOOPBACK = frozenset({'localhost', '127.0.0.1', '::1'})


class OAuthError(Exception):
    """An OAuth error (RFC 6749 section 5.2): a code, a fixed description, an HTTP status."""

    def __init__(self, error, description, status=400):
        super().__init__(description)
        self.error, self.description, self.status = error, description, status

    def payload(self):
        return {'error': self.error, 'error_description': self.description}


class Redirect(Exception):
    """Send the browser back to the client with an authorization response."""

    def __init__(self, location):
        super().__init__('redirect')
        self.location = location


class PasswordRefused(Exception):
    """The consent page refused the password; `reason` is wrong, locked or unset."""

    def __init__(self, reason, retry_seconds=0):
        super().__init__(reason)
        self.reason, self.retry_seconds = reason, retry_seconds


def _now():
    return int(time.time())


def token_hash(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _new_token(kind):
    return f'urdyn_{kind}_' + secrets.token_urlsafe(32)


def s256(verifier):
    """The PKCE S256 code challenge of a verifier (RFC 7636 section 4.2)."""
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


# ---------------------------------------------------------------- owner password

def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode('utf-8'), salt=salt, maxmem=_SCRYPT_MAXMEM, dklen=32, **_SCRYPT)
    return dict(scheme='scrypt', salt=base64.b64encode(salt).decode('ascii'),
                hash=base64.b64encode(digest).decode('ascii'), **_SCRYPT)


def check_password(password, stored):
    if not isinstance(stored, dict) or stored.get('scheme') != 'scrypt':
        return False
    try:
        salt, expected = base64.b64decode(stored['salt']), base64.b64decode(stored['hash'])
        digest = hashlib.scrypt(password.encode('utf-8'), salt=salt, n=stored['n'], r=stored['r'], p=stored['p'],
                                maxmem=_SCRYPT_MAXMEM, dklen=len(expected))
    except (KeyError, TypeError, ValueError):
        return False
    return hmac.compare_digest(digest, expected)


def principal_for(name, owner):
    """The author name memories written through a connection carry: 'ChatGPT' -> 'chatgpt'."""
    slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:48] or 'remote-app'
    return slug + '-app' if slug == owner else slug


# ---------------------------------------------------------------- state file

class Store:
    """Private state of the server: owner password, registered clients, connections.

    One JSON file (0600, in a 0700 directory). The running server and the admin
    commands change it under an exclusive lock, always starting from its latest
    content, and the server re-reads it when another process changed it: a
    connection revoked from the terminal stops working at its next request.
    """

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data = None
        self._seen = None
        self._index = {}

    @staticmethod
    def default_path():
        base = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local' / 'state')
        return base / 'urdyn' / 'serve' / 'state.json'

    def _signature(self):
        try:
            info = self.path.stat()
        except FileNotFoundError:
            return None
        return info.st_mtime_ns, info.st_size, info.st_ino

    def _read(self):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return dict(version=STATE_VERSION, password=None, clients={}, connections={})
        data = json.loads(raw)
        if (not isinstance(data, dict) or data.get('version') != STATE_VERSION
                or not isinstance(data.get('clients'), dict) or not isinstance(data.get('connections'), dict)):
            raise ValueError(f'{self.path} is not an urdyn serve state file (version {STATE_VERSION})')
        return data

    def _write(self, data):
        temp = self.path.with_name(self.path.name + '.tmp')
        descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, indent=1, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, self.path)

    @staticmethod
    def _build_index(data):
        index = {}
        for connection_id, connection in data['connections'].items():
            for token in connection.get('tokens', ()):
                index[token['hash']] = (connection_id, token)
        return index

    def data(self):
        """The current state (do not modify it), re-read when the file changed."""
        with self._lock:
            signature = self._signature()
            if self._data is None or signature != self._seen:
                self._data, self._seen = self._read(), signature
                self._index = self._build_index(self._data)
            return self._data

    @contextlib.contextmanager
    def change(self):
        """Modify the state; the change is written only if the block succeeds."""
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(self.path.with_name(self.path.name + '.lock'), os.O_RDWR | os.O_CREAT, 0o600)
            try:
                if fcntl is not None:
                    fcntl.flock(descriptor, fcntl.LOCK_EX)
                data = self._read()
                yield data
                self._write(data)
                self._data, self._seen = data, self._signature()
                self._index = self._build_index(data)
            finally:
                os.close(descriptor)  # also releases the lock

    def lookup(self, token):
        """(connection id, connection, token record) of a live token, else None."""
        with self._lock:
            data = self.data()
            found = self._index.get(token_hash(token))
            if found is None:
                return None
            connection_id, record = found
            expires = record.get('expires')
            if expires is not None and expires <= _now():
                return None
            return connection_id, data['connections'][connection_id], record


def set_password(store, password):
    if not isinstance(password, str) or len(password) < PASSWORD_MIN_CHARS:
        raise ValueError(f'the password needs at least {PASSWORD_MIN_CHARS} characters')
    stored = hash_password(password)
    with store.change() as data:
        data['password'] = stored


def create_token(store, name, brain, scopes, owner, days=None):
    """A named static bearer token for one Brain; returned once, stored as a hash.

    It is bound to the Brain's name, not to the public URL, so it keeps working
    when the server moves to another address.
    """
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._-]{0,47}', name):
        raise ValueError('the token name must be 1-48 letters, digits, spaces, dots, dashes or underscores')
    if days is not None and not 1 <= days <= 3650:
        raise ValueError('days must be between 1 and 3650')
    token, now = _new_token('st'), _now()
    record = dict(hash=token_hash(token), kind='static', expires=now + days * 86400 if days else None)
    with store.change() as data:
        if len(data['connections']) >= MAX_CONNECTIONS:
            raise ValueError(f'{MAX_CONNECTIONS} connections already exist; revoke one first')
        data['connections']['t-' + secrets.token_hex(8)] = dict(
            kind='token', client_id=None, name=name, host=None, principal=principal_for(name, owner),
            brain=brain, resource=None, scopes=list(scopes), created=now, last_used=None, tokens=[record],
            rotated=[])
    return token


def connections(store):
    """[(id, connection)] sorted by creation, without token hashes."""
    rows = []
    for connection_id, connection in store.data()['connections'].items():
        public = {k: v for k, v in connection.items() if k not in ('tokens', 'rotated')}
        public['expires'] = max((t['expires'] for t in connection['tokens'] if t.get('expires') is not None),
                                default=None) if connection['kind'] == 'oauth' else connection['tokens'][0].get('expires')
        rows.append((connection_id, public))
    return sorted(rows, key=lambda row: row[1]['created'])


def disconnect(store, connection_id):
    with store.change() as data:
        if data['connections'].pop(connection_id, None) is None:
            raise ValueError(f'no connection {connection_id}; see urdyn serve list')


# ---------------------------------------------------------------- clients

def _check_redirect_uri(uri):
    try:
        parts = urlsplit(uri)
        parts.port  # noqa: B018 -- raises on an invalid port
    except ValueError:
        raise OAuthError('invalid_redirect_uri', 'a redirect URI is not a valid URL') from None
    if parts.fragment or parts.username or parts.password or not parts.hostname:
        raise OAuthError('invalid_redirect_uri', 'a redirect URI has no host, or has credentials or a fragment')
    if parts.scheme == 'https' or parts.scheme == 'http' and parts.hostname in _LOOPBACK:
        return
    raise OAuthError('invalid_redirect_uri', 'redirect URIs must use https, or http on localhost')


def _redirect_matches(requested, registered):
    if requested == registered:
        return True
    # RFC 8252 section 7.3: a native app's loopback redirect may use any port.
    try:
        a, b = urlsplit(requested), urlsplit(registered)
        a.port, b.port  # noqa: B018
    except ValueError:
        return False
    return (a.scheme == b.scheme == 'http' and a.hostname in _LOOPBACK and a.hostname == b.hostname
            and a.path == b.path and a.query == b.query and not a.fragment)


def _public_address(text):
    address = ipaddress.ip_address(text.split('%', 1)[0])
    mapped = getattr(address, 'ipv4_mapped', None)
    if mapped is not None:
        address = mapped
    return address.is_global and not address.is_multicast


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS to a host name, connected to an address that was resolved and checked first."""

    def __init__(self, host, address, timeout):
        self._tls = ssl.create_default_context()
        super().__init__(host, 443, timeout=timeout, context=self._tls)
        self._address = address

    def connect(self):
        raw = socket.create_connection((self._address, 443), self.timeout)
        self.sock = self._tls.wrap_socket(raw, server_hostname=self.host)


def fetch_client_metadata(url):
    """GET a Client ID Metadata Document, refusing anything but a public HTTPS host.

    The URL comes from an unknown client, so the fetch must not become a way to
    reach this machine's network: the name is resolved once, every address must
    be public, the connection goes to that address (TLS still checks the name),
    redirects are not followed and the body is capped.
    """
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        port = -1
    if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.fragment
            or parts.path in ('', '/') or port not in (None, 443)):
        raise OAuthError('invalid_client', 'client_id must be an https URL with a path')
    try:
        infos = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
    except OSError:
        raise OAuthError('invalid_client', 'the host of the client metadata document does not resolve') from None
    addresses = [info[4][0] for info in infos]
    if not addresses or not all(_public_address(a) for a in addresses):
        raise OAuthError('invalid_client', 'the client metadata document is not on a public host')
    connection = _PinnedHTTPSConnection(parts.hostname, addresses[0], DOCUMENT_TIMEOUT)
    deadline = time.monotonic() + 2 * DOCUMENT_TIMEOUT  # a host that sends a byte at a time is cut off too
    try:
        connection.request('GET', parts.path + ('?' + parts.query if parts.query else ''),
                           headers={'Accept': 'application/json', 'User-Agent': 'urdyn-serve'})
        response = connection.getresponse()
        if response.status != 200:
            raise OAuthError('invalid_client', 'the client metadata document could not be fetched')
        body = b''
        while len(body) <= DOCUMENT_MAX_BYTES:
            if time.monotonic() > deadline:
                raise OAuthError('invalid_client', 'the client metadata document took too long to fetch')
            chunk = response.read1(4096)
            if not chunk:
                break
            body += chunk
    except (OSError, http.client.HTTPException):
        raise OAuthError('invalid_client', 'the client metadata document could not be fetched') from None
    finally:
        connection.close()
    if len(body) > DOCUMENT_MAX_BYTES:
        raise OAuthError('invalid_client', 'the client metadata document is too large')
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        raise OAuthError('invalid_client', 'the client metadata document is not JSON') from None


def client_from_document(url, document):
    """Name and usable redirect URIs of a client from its metadata document."""
    if not isinstance(document, dict) or document.get('client_id') != url:
        raise OAuthError('invalid_client', 'the client metadata document does not name its own URL as client_id')
    uris = document.get('redirect_uris')
    if not isinstance(uris, list) or not uris or len(uris) > 16:
        raise OAuthError('invalid_client', 'the client metadata document lists no redirect URIs')
    usable = []
    for uri in uris:
        try:
            if isinstance(uri, str):
                _check_redirect_uri(uri)
                usable.append(uri)
        except OAuthError:
            continue
    if not usable:
        raise OAuthError('invalid_client', 'the client metadata document lists no usable redirect URI')
    host = urlsplit(url).hostname
    name = document.get('client_name')
    name = name.strip()[:NAME_CHARS] if isinstance(name, str) and name.strip() else host
    return dict(name=name, redirect_uris=usable, host=host)


# ---------------------------------------------------------------- the server

class Access:
    """What a valid bearer token opens: one connection, one Brain, its scopes."""

    __slots__ = ('connection_id', 'principal', 'name', 'scopes')

    def __init__(self, connection_id, principal, name, scopes):
        self.connection_id, self.principal, self.name, self.scopes = connection_id, principal, name, scopes


def _authorization_response(redirect_uri, issuer, state, **fields):
    params = dict(fields)
    if state is not None:
        params['state'] = state
    params['iss'] = issuer
    return redirect_uri + ('&' if urlsplit(redirect_uri).query else '?') + urlencode(params)


class AuthorizationServer:
    """The OAuth endpoints of `urdyn serve`, independent of HTTP.

    `resources` maps the canonical URL of each Brain's MCP endpoint to its
    name; a token is valid only for the resource it was issued for.
    """

    failure_delay = 1.0  # seconds a wrong password costs; slows guessing, the lockout stops it

    def __init__(self, store, issuer, resources, *, owner, read_only=False, metadata_documents=True, fetch=None):
        self.store, self.issuer, self.owner = store, issuer, owner
        self.resources = dict(resources)
        self.read_only = read_only
        self.metadata_documents = metadata_documents
        self.fetch = fetch or fetch_client_metadata
        self._requests = {}
        self._codes = {}
        self._documents = {}
        self._failures = []
        self._lock = threading.Lock()

    def scopes(self):
        return (SCOPE_READ,) if self.read_only else SCOPES

    def metadata(self):
        """Authorization server metadata (RFC 8414)."""
        return dict(
            issuer=self.issuer,
            authorization_endpoint=self.issuer + '/oauth/authorize',
            token_endpoint=self.issuer + '/oauth/token',
            registration_endpoint=self.issuer + '/oauth/register',
            revocation_endpoint=self.issuer + '/oauth/revoke',
            response_types_supported=['code'],
            response_modes_supported=['query'],
            grant_types_supported=['authorization_code', 'refresh_token'],
            code_challenge_methods_supported=['S256'],
            token_endpoint_auth_methods_supported=['none'],
            revocation_endpoint_auth_methods_supported=['none'],
            scopes_supported=list(self.scopes()),
            authorization_response_iss_parameter_supported=True,
            client_id_metadata_document_supported=self.metadata_documents)

    def resource_metadata(self, resource):
        """Protected resource metadata (RFC 9728) of one Brain's MCP endpoint."""
        return dict(resource=resource, authorization_servers=[self.issuer], scopes_supported=list(self.scopes()),
                    bearer_methods_supported=['header'], resource_name=f'Urdyn Brain {self.resources[resource]}')

    # -- clients

    def register(self, request):
        """Dynamic Client Registration (RFC 7591): a public client with exact redirect URIs."""
        if not isinstance(request, dict):
            raise OAuthError('invalid_client_metadata', 'the registration must be a JSON object')
        uris = request.get('redirect_uris')
        if not isinstance(uris, list) or not 1 <= len(uris) <= 8 or not all(isinstance(u, str) for u in uris):
            raise OAuthError('invalid_redirect_uri', 'redirect_uris must list 1 to 8 URIs')
        for uri in uris:
            _check_redirect_uri(uri)
        name = request.get('client_name')
        name = name.strip()[:NAME_CHARS] if isinstance(name, str) and name.strip() else 'MCP client'
        client_id, now = 'urdyn-client-' + secrets.token_urlsafe(16), _now()
        with self.store.change() as data:
            clients = data['clients']
            if len(clients) >= MAX_CLIENTS:
                # Forget the oldest registration no connection uses; registering grants nothing.
                used = {c['client_id'] for c in data['connections'].values()}
                idle = sorted((c['created'], k) for k, c in clients.items() if k not in used)
                if not idle:
                    raise OAuthError('invalid_client_metadata', 'too many registered clients')
                del clients[idle[0][1]]
            clients[client_id] = dict(name=name, redirect_uris=list(uris), created=now)
        return dict(client_id=client_id, client_id_issued_at=now, client_name=name, redirect_uris=list(uris),
                    token_endpoint_auth_method='none', grant_types=['authorization_code', 'refresh_token'],
                    response_types=['code'])

    def client(self, client_id):
        """Name, redirect URIs and verified host of a client."""
        if not isinstance(client_id, str) or not 1 <= len(client_id) <= 512:
            raise OAuthError('invalid_client', 'client_id is missing')
        if client_id.startswith('https://'):
            if not self.metadata_documents:
                raise OAuthError('invalid_client', 'this server does not accept client metadata documents')
            with self._lock:
                cached = self._documents.get(client_id)
            if cached is not None and cached[0] > time.monotonic():
                return cached[1]
            client = client_from_document(client_id, self.fetch(client_id))
            with self._lock:
                if len(self._documents) >= 32:
                    self._documents.clear()
                self._documents[client_id] = (time.monotonic() + DOCUMENT_SECONDS, client)
            return client
        registered = self.store.data()['clients'].get(client_id)
        if registered is None:
            raise OAuthError('invalid_client', 'unknown client_id: register the client again')
        return dict(name=registered['name'], redirect_uris=registered['redirect_uris'], host=None)

    # -- authorization

    def _expire(self):
        now = _now()
        for table in (self._requests, self._codes):
            for key in [k for k, v in table.items() if v['expires'] <= now]:
                del table[key]

    @staticmethod
    def _single(params, name):
        value = params.get(name)
        if isinstance(value, list):
            if len(set(value)) > 1:
                raise OAuthError('invalid_request', f'{name} is given more than once')
            value = value[0] if value else None
        return value

    def begin(self, params):
        """Check an authorization request; return (request id, pending request) for the consent page.

        A bad client or redirect URI raises OAuthError: the browser must not be
        sent anywhere. Any other problem raises Redirect back to the client.
        """
        client_id = self._single(params, 'client_id')
        client = self.client(client_id)
        redirect_uri = self._single(params, 'redirect_uri')
        if redirect_uri is None:
            if len(client['redirect_uris']) != 1:
                raise OAuthError('invalid_request', 'redirect_uri is required')
            redirect_uri = client['redirect_uris'][0]
        if not isinstance(redirect_uri, str) or not any(_redirect_matches(redirect_uri, r)
                                                        for r in client['redirect_uris']):
            raise OAuthError('invalid_request', 'redirect_uri is not registered for this client')
        _check_redirect_uri(redirect_uri)
        state = self._single(params, 'state')
        if state is not None and len(state) > 2048:
            raise OAuthError('invalid_request', 'state is too long')

        def back(error, description):
            return Redirect(_authorization_response(redirect_uri, self.issuer, state, error=error,
                                                    error_description=description))

        if self._single(params, 'response_type') != 'code':
            raise back('unsupported_response_type', 'only response_type=code is supported')
        challenge = self._single(params, 'code_challenge')
        if (self._single(params, 'code_challenge_method') != 'S256' or not isinstance(challenge, str)
                or not _PKCE.fullmatch(challenge)):
            raise back('invalid_request', 'PKCE with code_challenge_method=S256 is required')
        resource = self._single(params, 'resource')
        if resource in (None, ''):
            if len(self.resources) != 1:
                raise back('invalid_request', 'resource is required: the URL of the Brain MCP endpoint')
            resource = next(iter(self.resources))
        elif resource.rstrip('/') in self.resources:
            resource = resource.rstrip('/')
        else:
            raise back('invalid_target', 'resource is not a Brain served here')
        asked = (self._single(params, 'scope') or '').split()
        # Unknown scopes are ignored (RFC 6749 section 3.3); no scope means all offered.
        scopes = [s for s in self.scopes() if not asked or s in asked or s == SCOPE_READ]
        pending = dict(client_id=client_id, client=client, redirect_uri=redirect_uri, state=state,
                       challenge=challenge, resource=resource, scopes=scopes, expires=_now() + REQUEST_SECONDS)
        request_id = secrets.token_urlsafe(24)
        with self._lock:
            self._expire()
            while len(self._requests) >= PENDING_REQUESTS:
                del self._requests[min(self._requests, key=lambda k: self._requests[k]['expires'])]
            self._requests[request_id] = pending
        return request_id, pending

    def pending(self, request_id):
        with self._lock:
            self._expire()
            return self._requests.get(request_id) if isinstance(request_id, str) else None

    def _check_password(self, password):
        stored = self.store.data().get('password')
        if stored is None:
            raise PasswordRefused('unset')
        now = time.monotonic()
        with self._lock:
            self._failures = [t for t in self._failures if now - t < LOCK_SECONDS]
            if len(self._failures) >= LOCK_AFTER_FAILURES:
                raise PasswordRefused('locked', int(LOCK_SECONDS - (now - self._failures[0])) + 1)
            # Counted as a failure until it proves right, so parallel guesses share the same five tries.
            self._failures.append(now)
        if not isinstance(password, str) or not 1 <= len(password) <= 1024 or not check_password(password, stored):
            time.sleep(self.failure_delay)
            raise PasswordRefused('wrong')
        with self._lock:
            self._failures.clear()

    def decide(self, request_id, *, approve, password='', allow_write=True):
        """Approve (with the owner password) or deny a pending request: the URL to go to next."""
        pending = self.pending(request_id)
        if pending is None:
            raise OAuthError('invalid_request', 'this approval page has expired: start again from the app')
        if not approve:
            with self._lock:
                self._requests.pop(request_id, None)
            return _authorization_response(pending['redirect_uri'], self.issuer, pending['state'],
                                           error='access_denied', error_description='the owner denied the request')
        self._check_password(password)
        with self._lock:
            if self._requests.pop(request_id, None) is None:
                raise OAuthError('invalid_request', 'this approval page was already used')
            code = secrets.token_urlsafe(32)
            scopes = [s for s in pending['scopes'] if s != SCOPE_WRITE or allow_write]
            self._codes[token_hash(code)] = dict(pending, scopes=scopes, expires=_now() + CODE_SECONDS)
        return _authorization_response(pending['redirect_uri'], self.issuer, pending['state'], code=code)

    # -- tokens

    def token(self, form):
        """The token endpoint: exchange a code, or refresh."""
        grant_type = self._single(form, 'grant_type')
        if grant_type == 'authorization_code':
            return self._exchange(form)
        if grant_type == 'refresh_token':
            return self._refresh(form)
        raise OAuthError('unsupported_grant_type', 'grant_type must be authorization_code or refresh_token')

    def _exchange(self, form):
        code = self._single(form, 'code')
        if not isinstance(code, str) or not code:
            raise OAuthError('invalid_request', 'code is required')
        with self._lock:
            self._expire()
            granted = self._codes.pop(token_hash(code), None)  # one use, whatever happens next
        if granted is None:
            raise OAuthError('invalid_grant', 'the code is invalid, expired or already used')
        if self._single(form, 'client_id') != granted['client_id']:
            raise OAuthError('invalid_grant', 'the code was issued to another client')
        redirect_uri = self._single(form, 'redirect_uri')
        if redirect_uri is not None and redirect_uri != granted['redirect_uri']:
            raise OAuthError('invalid_grant', 'redirect_uri differs from the authorization request')
        verifier = self._single(form, 'code_verifier')
        if (not isinstance(verifier, str) or not _PKCE.fullmatch(verifier)
                or not hmac.compare_digest(s256(verifier), granted['challenge'])):
            raise OAuthError('invalid_grant', 'code_verifier does not match the code_challenge')
        resource = self._single(form, 'resource')
        if resource not in (None, '') and resource.rstrip('/') != granted['resource']:
            raise OAuthError('invalid_target', 'resource differs from the authorization request')
        client, now = granted['client'], _now()
        access, refresh = _new_token('at'), _new_token('rt')
        connection = dict(
            kind='oauth', client_id=granted['client_id'], name=client['name'], host=client['host'],
            principal=principal_for(client['name'], self.owner), resource=granted['resource'],
            brain=self.resources[granted['resource']],
            scopes=granted['scopes'], created=now, last_used=now, rotated=[],
            tokens=[dict(hash=token_hash(access), kind='access', expires=now + ACCESS_SECONDS),
                    dict(hash=token_hash(refresh), kind='refresh', expires=now + REFRESH_SECONDS)])
        with self.store.change() as data:
            apps = [(c['last_used'] or 0, k) for k, c in data['connections'].items() if c['kind'] == 'oauth']
            if len(data['connections']) >= MAX_CONNECTIONS and apps:
                del data['connections'][min(apps)[1]]
            data['connections']['c-' + secrets.token_hex(8)] = connection
        return dict(access_token=access, token_type='Bearer', expires_in=ACCESS_SECONDS,
                    refresh_token=refresh, scope=' '.join(granted['scopes']))

    def _refresh(self, form):
        presented = self._single(form, 'refresh_token')
        if not isinstance(presented, str) or not presented:
            raise OAuthError('invalid_request', 'refresh_token is required')
        digest, now, reused = token_hash(presented), _now(), False
        with self.store.change() as data:
            for connection_id, connection in data['connections'].items():
                if digest in connection.get('rotated', ()):
                    # The same refresh token twice: one copy is stolen. Close the connection.
                    del data['connections'][connection_id]
                    reused = True
                    break
                record = next((t for t in connection['tokens'] if t['hash'] == digest), None)
                if record is not None:
                    break
            else:
                connection = record = None
            if not reused:
                if record is None or record['kind'] != 'refresh' or record['expires'] <= now:
                    raise OAuthError('invalid_grant', 'the refresh token is invalid or expired: connect again')
                client_id = self._single(form, 'client_id')
                if client_id is not None and client_id != connection['client_id']:
                    raise OAuthError('invalid_grant', 'the refresh token was issued to another client')
                resource = self._single(form, 'resource')
                if resource not in (None, '') and resource.rstrip('/') != connection['resource']:
                    raise OAuthError('invalid_target', 'resource differs from the connection')
                asked = (self._single(form, 'scope') or '').split()
                scopes = [s for s in connection['scopes'] if not asked or s in asked]
                if not scopes:
                    raise OAuthError('invalid_scope', 'the scope asked was not granted')
                access, refresh = _new_token('at'), _new_token('rt')
                live = [t for t in connection['tokens'] if t['kind'] == 'access' and t['expires'] > now][-3:]
                connection['tokens'] = live + [
                    dict(hash=token_hash(access), kind='access', expires=now + ACCESS_SECONDS, scopes=scopes),
                    dict(hash=token_hash(refresh), kind='refresh', expires=now + REFRESH_SECONDS)]
                connection['rotated'] = (connection.get('rotated', []) + [digest])[-16:]
                connection['last_used'] = now
        if reused:
            raise OAuthError('invalid_grant', 'this refresh token was already used: the connection is closed')
        return dict(access_token=access, token_type='Bearer', expires_in=ACCESS_SECONDS,
                    refresh_token=refresh, scope=' '.join(scopes))

    def revoke(self, form):
        """Token revocation (RFC 7009): end the connection the token belongs to."""
        presented = self._single(form, 'token')
        if not isinstance(presented, str) or not presented:
            raise OAuthError('invalid_request', 'token is required')
        digest = token_hash(presented)
        if self.store.lookup(presented) is None and not any(
                digest in c.get('rotated', ()) for c in self.store.data()['connections'].values()):
            return  # unknown tokens are not an error (RFC 7009 section 2.2)
        with self.store.change() as data:
            for connection_id, connection in list(data['connections'].items()):
                if digest in connection.get('rotated', ()) or any(t['hash'] == digest for t in connection['tokens']):
                    del data['connections'][connection_id]

    def authenticate(self, presented, resource):
        """The Access a bearer token gives to this resource, or None."""
        if not isinstance(presented, str) or not presented or len(presented) > 512:
            return None
        found = self.store.lookup(presented)
        if found is None:
            return None
        connection_id, connection, record = found
        if record['kind'] == 'access':
            if connection['resource'] != resource:
                return None
        elif record['kind'] != 'static' or connection.get('brain') != self.resources.get(resource):
            return None
        now = _now()
        if (connection.get('last_used') or 0) < now - TOUCH_SECONDS:
            try:
                with self.store.change() as data:
                    if connection_id in data['connections']:
                        data['connections'][connection_id]['last_used'] = now
            except OSError:
                pass  # bookkeeping only
        scopes = record.get('scopes') or connection['scopes']
        return Access(connection_id, connection['principal'], connection['name'], frozenset(scopes))


# ---------------------------------------------------------------- consent page

_TEXT = {
    'en': dict(
        title='Connect {app} to your memory', lead='{app} asks to use your Urdyn Brain {brain}.',
        verified='{app}, from {host}', declared='{app} (the name the app gives itself)',
        read='Read the memories, notes and documents of this Brain', write='Save new memories, signed {author}',
        back='Afterwards you go back to {host}.', local='The app runs on this computer.',
        caution='Approve only an app you are adding yourself, right now.', password='Urdyn password',
        allow_write='Allow saving new memories', approve='Approve', deny='Deny', wrong='Wrong password.',
        locked='Too many wrong passwords. Try again in {minutes} minutes.',
        unset='No password is set. On the computer that runs Urdyn: urdyn serve password',
        error='This request cannot continue', expired='This page has expired. Start again from the app.'),
    'it': dict(
        title='Collega {app} alla tua memoria', lead='{app} chiede di usare il tuo Brain Urdyn {brain}.',
        verified='{app}, da {host}', declared='{app} (il nome che l’app dà a sé stessa)',
        read='Leggere memorie, note e documenti di questo Brain', write='Salvare nuove memorie, firmate {author}',
        back='Poi torni su {host}.', local='L’app gira su questo computer.',
        caution='Approva solo un’app che stai aggiungendo tu, adesso.', password='Password di Urdyn',
        allow_write='Permetti di salvare nuove memorie', approve='Approva', deny='Rifiuta',
        wrong='Password sbagliata.', locked='Troppe password sbagliate. Riprova tra {minutes} minuti.',
        unset='Nessuna password impostata. Sul computer dove gira Urdyn: urdyn serve password',
        error='La richiesta non può continuare', expired='Questa pagina è scaduta. Ricomincia dall’app.'),
}

_STYLE = ('body{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f6f6f4;color:#1c1c1a}'
          'main{max-width:30rem;margin:2rem auto;padding:1.5rem;background:#fff;border-radius:12px;'
          'box-shadow:0 1px 3px #0002}h1{font-size:1.35rem;margin:0 0 .75rem}ul{padding-left:1.2rem}'
          '.note{color:#5a5a55;font-size:.92rem}.error{color:#a3261d;font-weight:600}'
          'label{display:block;margin:.9rem 0}input[type=password]{width:100%;box-sizing:border-box;'
          'padding:.6rem;font-size:1rem;border:1px solid #bbb;border-radius:8px;margin-top:.25rem}'
          '.row{display:flex;gap:.75rem;margin-top:1rem}button{flex:1;padding:.7rem;font-size:1rem;'
          'border-radius:8px;border:1px solid #1c1c1a;background:#1c1c1a;color:#fff}'
          'button.secondary{background:#fff;color:#1c1c1a}')


def language(accept_language):
    first = (accept_language or '').split(',', 1)[0].strip().lower()
    return 'it' if first.startswith('it') else 'en'


def _page(lang, title, body):
    return ('<!doctype html><html lang="' + lang + '"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>' + html.escape(title)
            + '</title><style>' + _STYLE + '</style></head><body><main>' + body + '</main></body></html>')


def consent_page(request_id, pending, brain, author, lang='en', problem=None):
    """The approval page: which app, from where, which Brain, which permissions."""
    t, e = _TEXT[lang], html.escape
    client = pending['client']
    app = '<b>' + e(client['name']) + '</b>'
    redirect_host = urlsplit(pending['redirect_uri']).hostname or ''
    who = (t['verified'].format(app=app, host='<b>' + e(client['host']) + '</b>') if client['host']
           else t['declared'].format(app=app))
    items = '<li>' + e(t['read']) + '</li>'
    if SCOPE_WRITE in pending['scopes']:
        items += '<li>' + e(t['write'].format(author=author)) + '</li>'
    where = t['local'] if redirect_host in _LOOPBACK else t['back'].format(host=redirect_host)
    body = ('<h1>' + e(t['title'].format(app=client['name'])) + '</h1>'
            + '<p>' + t['lead'].format(app=who, brain='<b>' + e(brain) + '</b>') + '</p>'
            + '<ul>' + items + '</ul>'
            + '<p class="note">' + e(where) + ' ' + e(t['caution']) + '</p>')
    if problem:
        body += '<p class="error" role="alert">' + e(problem) + '</p>'
    body += ('<form method="post" action="/oauth/authorize">'
             '<input type="hidden" name="request" value="' + e(request_id) + '">'
             '<label>' + e(t['password']) + '<input type="password" name="password" '
             'autocomplete="current-password" required autofocus></label>')
    if SCOPE_WRITE in pending['scopes']:
        body += ('<label><input type="checkbox" name="write" value="1" checked> '
                 + e(t['allow_write']) + '</label>')
    body += ('<div class="row"><button name="decision" value="approve">' + e(t['approve']) + '</button>'
             '<button name="decision" value="deny" class="secondary" formnovalidate>' + e(t['deny'])
             + '</button></div></form>')
    return _page(lang, t['title'].format(app=client['name']), body)


def password_problem(refusal, lang='en'):
    t = _TEXT[lang]
    if refusal.reason == 'locked':
        return t['locked'].format(minutes=max(1, (refusal.retry_seconds + 59) // 60))
    return t['unset'] if refusal.reason == 'unset' else t['wrong']


def error_page(description, lang='en'):
    t = _TEXT[lang]
    return _page(lang, t['error'], '<h1>' + html.escape(t['error']) + '</h1><p>' + html.escape(description) + '</p>')

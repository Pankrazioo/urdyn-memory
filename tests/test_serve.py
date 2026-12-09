"""`urdyn serve`: MCP over Streamable HTTP for remote apps, behind OAuth 2.1 sign-in."""
import http.client
import json
import os
import re
import secrets
import stat
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from urdyn import Urdyn
from urdyn.system import oauth
from urdyn.system.serve import RemoteServer, Served, main as serve_main

PASSWORD = 'correct horse battery'
CLAUDE_REDIRECT = 'https://claude.ai/api/mcp/auth_callback'
CLAUDE_CODE = 'https://claude.ai/oauth/claude-code-client-metadata'
CLAUDE_CODE_DOCUMENT = {
    'client_id': CLAUDE_CODE, 'client_name': 'Claude Code', 'client_uri': 'https://claude.ai',
    'redirect_uris': ['http://localhost/callback', 'http://127.0.0.1/callback'],
    'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'],
    'token_endpoint_auth_method': 'none'}
INIT = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
        'params': {'protocolVersion': '2025-11-25', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}}


class Client:
    """A minimal HTTP client that never follows redirects."""

    def __init__(self, port):
        self.port = port

    def request(self, method, path, body=None, headers=None, form=None):
        headers = {'Host': f'127.0.0.1:{self.port}', **(headers or {})}
        if form is not None:
            body = urlencode(form, doseq=True).encode()
            headers.setdefault('Content-Type', 'application/x-www-form-urlencoded')
        elif isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            headers.setdefault('Content-Type', 'application/json')
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
        finally:
            connection.close()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'state'))
    monkeypatch.setattr(oauth.AuthorizationServer, 'failure_delay', 0)
    store = oauth.Store(tmp_path / 'serve' / 'state.json')
    oauth.set_password(store, PASSWORD)
    bakery = Urdyn.create(tmp_path / 'bakery', 'general')
    kitchen = Urdyn.create(tmp_path / 'kitchen', 'general')
    documents = {CLAUDE_CODE: CLAUDE_CODE_DOCUMENT}
    servers = []

    def start(read_only=False, brains=('bakery',), public=None):
        served = [Served(name, {'bakery': bakery, 'kitchen': kitchen}[name]) for name in brains]
        server = RemoteServer(served, public, store=store, read_only=read_only, owner='owner',
                              fetch=lambda url: documents[url])
        port = server.bind('127.0.0.1', 0)  # no public URL: this computer only, http://127.0.0.1:PORT
        server.start()
        servers.append(server)
        return server, Client(port)

    yield dict(start=start, store=store, bakery=bakery, tmp=tmp_path)
    for server in servers:
        server.close()


def pkce():
    verifier = secrets.token_urlsafe(48)
    return verifier, oauth.s256(verifier)


def register(client, redirect=CLAUDE_REDIRECT, name='Claude'):
    status, _, body = client.request('POST', '/oauth/register',
                                     {'redirect_uris': [redirect], 'client_name': name,
                                      'token_endpoint_auth_method': 'none'})
    assert status == 201, body
    return json.loads(body)['client_id']


def sign_in(server, client, client_id, redirect=CLAUDE_REDIRECT, *, brain='bakery', write=True, scope=None):
    """The whole authorization code flow; returns the token response."""
    verifier, challenge = pkce()
    query = dict(response_type='code', client_id=client_id, redirect_uri=redirect, state='s-42',
                 code_challenge=challenge, code_challenge_method='S256', resource=server.resource(brain))
    if scope is not None:
        query['scope'] = scope
    status, _, page = client.request('GET', '/oauth/authorize?' + urlencode(query))
    assert status == 200, page
    request_id = re.search(rb'name="request" value="([^"]+)"', page).group(1).decode()
    form = dict(request=request_id, password=PASSWORD, decision='approve', **({'write': '1'} if write else {}))
    status, headers, _ = client.request('POST', '/oauth/authorize', form=form)
    assert status == 303
    back = urlsplit(headers['location'])
    params = {k: v[0] for k, v in parse_qs(back.query).items()}
    assert params['state'] == 's-42' and params['iss'] == server.public
    status, _, body = client.request('POST', '/oauth/token', form=dict(
        grant_type='authorization_code', code=params['code'], code_verifier=verifier, client_id=client_id,
        redirect_uri=redirect, resource=server.resource(brain)))
    assert status == 200, body
    return json.loads(body)


def mcp(client, token, message, session=None, brain='bakery'):
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/json, text/event-stream'}
    if session:
        headers['Mcp-Session-Id'] = session
        headers['MCP-Protocol-Version'] = '2025-11-25'
    return client.request('POST', f'/{brain}/mcp', message, headers)


def open_session(client, token, brain='bakery'):
    status, headers, body = mcp(client, token, INIT, brain=brain)
    assert status == 200, body
    assert json.loads(body)['result']['serverInfo']['name'] == 'urdyn'
    return headers['mcp-session-id']


def call(client, token, session, identity, name, **arguments):
    status, _, body = mcp(client, token, {'jsonrpc': '2.0', 'id': identity, 'method': 'tools/call',
                                          'params': {'name': name, 'arguments': arguments}}, session)
    assert status == 200, body
    result = json.loads(body)['result']
    return json.loads(result['content'][0]['text']), result['isError']


def test_discovery_documents_name_the_brain_and_the_sign_in(setup):
    server, client = setup['start']()
    status, _, body = client.request('GET', '/.well-known/oauth-protected-resource/bakery/mcp')
    assert status == 200
    resource = json.loads(body)
    assert resource['resource'] == server.resource('bakery')
    assert resource['authorization_servers'] == [server.public]
    assert resource['scopes_supported'] == ['urdyn.read', 'urdyn.write']
    assert json.loads(client.request('GET', '/.well-known/oauth-protected-resource')[2]) == resource
    meta = json.loads(client.request('GET', '/.well-known/oauth-authorization-server')[2])
    assert meta['issuer'] == server.public
    assert meta['code_challenge_methods_supported'] == ['S256']
    assert meta['token_endpoint_auth_methods_supported'] == ['none']
    assert meta['authorization_response_iss_parameter_supported'] is True
    assert meta['client_id_metadata_document_supported'] is True
    assert meta['registration_endpoint'] == server.public + '/oauth/register'


def test_an_unauthenticated_request_gets_the_discovery_challenge(setup):
    server, client = setup['start']()
    status, headers, _ = mcp(client, '', INIT)
    assert status == 401
    challenge = headers['www-authenticate']
    assert f'resource_metadata="{server.public}/.well-known/oauth-protected-resource/bakery/mcp"' in challenge
    assert 'scope="urdyn.read urdyn.write"' in challenge
    status, headers, _ = mcp(client, 'urdyn_at_forged', INIT)
    assert status == 401 and 'error="invalid_token"' in headers['www-authenticate']


def test_sign_in_with_registration_then_the_app_reads_and_writes(setup):
    server, client = setup['start']()
    setup['bakery'].remember('Il fornitore del pesce è Mario, consegna il martedì.', kind='decision')
    client_id = register(client)
    status, _, page = client.request('GET', '/oauth/authorize?' + urlencode(dict(
        response_type='code', client_id=client_id, redirect_uri=CLAUDE_REDIRECT, code_challenge=pkce()[1],
        code_challenge_method='S256', resource=server.resource('bakery'))), headers={'Accept-Language': 'it-IT'})
    assert status == 200
    text = page.decode()
    assert 'Claude' in text and 'bakery' in text and 'claude.ai' in text and 'Password di Urdyn' in text
    tokens = sign_in(server, client, client_id)
    assert tokens['token_type'] == 'Bearer' and tokens['scope'] == 'urdyn.read urdyn.write'
    session = open_session(client, tokens['access_token'])
    status, _, body = mcp(client, tokens['access_token'], {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}, session)
    tools = {t['name']: t for t in json.loads(body)['result']['tools']}
    assert tools['memory_search']['annotations']['readOnlyHint'] is True
    assert tools['memory_write']['annotations']['destructiveHint'] is False
    packet, error = call(client, tokens['access_token'], session, 3, 'memory_search', text='fornitore del pesce')
    assert not error and packet['notes'][0]['value'].startswith('Il fornitore del pesce')
    receipt, error = call(client, tokens['access_token'], session, 4, 'memory_write', key='pane',
                          value='Il pane arriva alle sei.', role='decision', source='user said in chat')
    assert not error and receipt['origin'] == 'inferred'
    found, _ = call(client, tokens['access_token'], session, 5, 'memory_search', text='quando arriva il pane')
    item = next(i for i in found['items'] if i['memory_id'] == receipt['memory_id'])
    assert item['author'] == 'claude'  # signed by the app, never by the owner


def test_a_metadata_document_client_with_a_loopback_redirect_on_any_port(setup):
    server, client = setup['start']()
    tokens = sign_in(server, client, CLAUDE_CODE, 'http://localhost:53682/callback')
    session = open_session(client, tokens['access_token'])
    assert session
    status, _, page = client.request('GET', '/oauth/authorize?' + urlencode(dict(
        response_type='code', client_id=CLAUDE_CODE, redirect_uri='https://evil.example/callback',
        code_challenge=pkce()[1], code_challenge_method='S256')))
    assert status == 400 and b'not registered' in page  # an unknown redirect is never followed


def test_requests_that_break_the_rules_are_sent_back_with_iss(setup):
    server, client = setup['start']()
    client_id = register(client)
    status, headers, _ = client.request('GET', '/oauth/authorize?' + urlencode(dict(
        response_type='code', client_id=client_id, redirect_uri=CLAUDE_REDIRECT, state='x')))
    assert status == 302
    params = parse_qs(urlsplit(headers['location']).query)
    assert params['error'] == ['invalid_request'] and params['iss'] == [server.public] and params['state'] == ['x']
    status, headers, _ = client.request('GET', '/oauth/authorize?' + urlencode(dict(
        response_type='code', client_id=client_id, redirect_uri=CLAUDE_REDIRECT, code_challenge=pkce()[1],
        code_challenge_method='S256', resource='https://elsewhere.example/mcp')))
    assert parse_qs(urlsplit(headers['location']).query)['error'] == ['invalid_target']
    status, _, page = client.request('GET', '/oauth/authorize?' + urlencode(dict(
        response_type='code', client_id='urdyn-client-unknown', redirect_uri=CLAUDE_REDIRECT)))
    assert status == 400 and b'register' in page


def test_codes_need_the_verifier_and_work_once(setup):
    server, client = setup['start']()
    client_id = register(client)
    verifier, challenge = pkce()
    status, _, page = client.request('GET', '/oauth/authorize?' + urlencode(dict(
        response_type='code', client_id=client_id, redirect_uri=CLAUDE_REDIRECT, code_challenge=challenge,
        code_challenge_method='S256', resource=server.resource('bakery'))))
    request_id = re.search(rb'name="request" value="([^"]+)"', page).group(1).decode()
    _, headers, _ = client.request('POST', '/oauth/authorize', form=dict(request=request_id, password=PASSWORD,
                                                                          decision='approve', write='1'))
    code = parse_qs(urlsplit(headers['location']).query)['code'][0]
    form = dict(grant_type='authorization_code', code=code, client_id=client_id, redirect_uri=CLAUDE_REDIRECT)
    status, _, body = client.request('POST', '/oauth/token', form=dict(form, code_verifier=pkce()[0]))
    assert status == 400 and json.loads(body)['error'] == 'invalid_grant'
    status, _, body = client.request('POST', '/oauth/token', form=dict(form, code_verifier=verifier))
    assert status == 400 and json.loads(body)['error'] == 'invalid_grant'  # the failed try used the code up


def test_wrong_passwords_lock_the_page(setup):
    server, client = setup['start']()
    client_id = register(client)
    status, _, page = client.request('GET', '/oauth/authorize?' + urlencode(dict(
        response_type='code', client_id=client_id, redirect_uri=CLAUDE_REDIRECT, code_challenge=pkce()[1],
        code_challenge_method='S256')))
    request_id = re.search(rb'name="request" value="([^"]+)"', page).group(1).decode()
    for _ in range(oauth.LOCK_AFTER_FAILURES):
        status, _, page = client.request('POST', '/oauth/authorize', form=dict(
            request=request_id, password='not the password', decision='approve'))
        assert status == 200 and b'Wrong password' in page
    status, _, page = client.request('POST', '/oauth/authorize', form=dict(
        request=request_id, password=PASSWORD, decision='approve'))
    assert status == 200 and b'Too many wrong passwords' in page
    status, headers, _ = client.request('POST', '/oauth/authorize', form=dict(request=request_id, decision='deny'))
    assert status == 303 and parse_qs(urlsplit(headers['location']).query)['error'] == ['access_denied']


def test_refresh_replaces_the_token_and_a_replayed_one_closes_the_connection(setup):
    server, client = setup['start']()
    client_id = register(client)
    first = sign_in(server, client, client_id)
    form = dict(grant_type='refresh_token', refresh_token=first['refresh_token'], client_id=client_id)
    status, _, body = client.request('POST', '/oauth/token', form=form)
    assert status == 200
    second = json.loads(body)
    assert second['refresh_token'] != first['refresh_token']
    assert open_session(client, second['access_token'])
    status, _, body = client.request('POST', '/oauth/token', form=form)  # the replaced token, again
    assert status == 400 and json.loads(body)['error'] == 'invalid_grant'
    assert mcp(client, second['access_token'], INIT)[0] == 401  # the whole connection is closed
    assert oauth.connections(setup['store']) == []


def test_a_token_opens_only_its_own_brain(setup):
    server, client = setup['start'](brains=('bakery', 'kitchen'))
    client_id = register(client)
    tokens = sign_in(server, client, client_id, brain='kitchen')
    assert open_session(client, tokens['access_token'], brain='kitchen')
    assert mcp(client, tokens['access_token'], INIT, brain='bakery')[0] == 401
    assert client.request('GET', '/.well-known/oauth-protected-resource')[0] == 404  # two Brains: no default


def test_the_owner_can_approve_read_only(setup):
    server, client = setup['start']()
    tokens = sign_in(server, client, register(client), write=False)
    assert tokens['scope'] == 'urdyn.read'
    session = open_session(client, tokens['access_token'])
    _, _, body = mcp(client, tokens['access_token'], {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}, session)
    assert 'memory_write' not in {t['name'] for t in json.loads(body)['result']['tools']}
    read_only_server, read_only_client = setup['start'](read_only=True)
    status, _, body = read_only_client.request('GET', '/.well-known/oauth-authorization-server')
    assert json.loads(body)['scopes_supported'] == ['urdyn.read']


def test_sessions_belong_to_one_connection(setup):
    server, client = setup['start']()
    client_id = register(client)
    mine, other = sign_in(server, client, client_id), sign_in(server, client, client_id)
    session = open_session(client, mine['access_token'])
    listing = {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}
    status, _, body = mcp(client, mine['access_token'], listing)
    assert status == 400 and json.loads(body)['error']['code'] == -32600  # no session: a later-revision probe
    assert mcp(client, other['access_token'], listing, session)[0] == 404
    assert mcp(client, mine['access_token'], listing, 'unknown-session')[0] == 404
    assert mcp(client, mine['access_token'], {'jsonrpc': '2.0', 'method': 'notifications/initialized'}, session)[0] == 202
    headers = {'Authorization': 'Bearer ' + mine['access_token'], 'Mcp-Session-Id': session}
    assert client.request('GET', '/bakery/mcp', headers=headers)[0] == 405
    assert client.request('DELETE', '/bakery/mcp', headers=headers)[0] == 204
    assert mcp(client, mine['access_token'], listing, session)[0] == 404


def test_foreign_origins_and_host_names_are_refused(setup):
    server, client = setup['start']()
    assert client.request('GET', '/healthz', headers={'Origin': 'https://evil.example'})[0] == 403
    assert client.request('GET', '/healthz', headers={'Origin': 'https://chatgpt.com'})[0] == 200
    assert client.request('GET', '/healthz', headers={'Host': 'evil.example'})[0] == 421


def test_static_tokens_and_revocation_from_the_terminal(setup):
    server, client = setup['start']()
    token = oauth.create_token(setup['store'], 'hermes', 'bakery', oauth.SCOPES, 'owner')
    assert open_session(client, token)
    (connection_id, connection), = oauth.connections(setup['store'])
    assert connection['principal'] == 'hermes' and connection['brain'] == 'bakery'
    oauth.disconnect(oauth.Store(setup['store'].path), connection_id)  # another process, same file
    assert mcp(client, token, INIT)[0] == 401


def test_the_state_file_is_private_and_holds_no_token(setup):
    server, client = setup['start']()
    tokens = sign_in(server, client, register(client))
    path = setup['store'].path
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    text = path.read_text()
    assert tokens['access_token'] not in text and tokens['refresh_token'] not in text
    assert PASSWORD not in text


def test_client_metadata_is_never_fetched_from_a_private_address():
    for url in ('https://127.0.0.1/client.json', 'https://localhost/client.json', 'http://example.com/client.json',
                'https://example.com', 'https://10.0.0.8/c.json', 'https://example.com:8443/c.json'):
        with pytest.raises(oauth.OAuthError):
            oauth.fetch_client_metadata(url)
    with pytest.raises(oauth.OAuthError):
        oauth.client_from_document(CLAUDE_CODE, dict(CLAUDE_CODE_DOCUMENT, client_id='https://other.example/c'))
    client = oauth.client_from_document(CLAUDE_CODE, CLAUDE_CODE_DOCUMENT)
    assert client == dict(name='Claude Code', redirect_uris=CLAUDE_CODE_DOCUMENT['redirect_uris'], host='claude.ai')


def test_admin_commands(setup, monkeypatch, capsys):
    monkeypatch.setattr(oauth.Store, 'default_path', staticmethod(lambda: setup['store'].path))
    answers = iter(['another long password', 'another long password'])
    monkeypatch.setattr('getpass.getpass', lambda prompt='': next(answers))
    assert serve_main(['password']) == 0
    assert oauth.check_password('another long password', setup['store'].data()['password'])
    capsys.readouterr()
    assert serve_main(['token', 'hermes', '--brain', 'bakery', '--read-only']) == 0
    assert capsys.readouterr().out.startswith('Authorization: Bearer urdyn_st_')
    assert serve_main(['list']) == 0
    listing = capsys.readouterr().out
    assert 'hermes' in listing and 'read-only' in listing
    connection_id = listing.split()[0]
    assert serve_main(['revoke', connection_id]) == 0
    assert oauth.connections(setup['store']) == []


def test_a_silent_connection_frees_its_slot(setup, monkeypatch):
    import socket
    import time
    from urdyn.system import serve
    monkeypatch.setattr(serve._Handler, 'timeout', 0.5)
    server, client = setup['start']()
    silent = socket.create_connection(('127.0.0.1', client.port))
    try:
        silent.sendall(b'GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n')  # headers never finished
        started = time.monotonic()
        silent.settimeout(5)
        assert silent.recv(1024) == b''  # the server hangs up
        assert time.monotonic() - started < 3
    finally:
        silent.close()
    status, _, _ = client.request('GET', '/healthz')
    assert status == 200


def test_connections_are_dropped_after_twenty_silent_seconds():
    from urdyn.system import serve
    assert serve._Handler.timeout == 20

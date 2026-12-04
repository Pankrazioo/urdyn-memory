"""Linux trusted launcher: the entire consumer process tree is confined.

No automatic downgrade. No global configuration edits. The host owns Grant and
may explicitly mount a client executable and its existing authentication file.
The model never chooses mounts, process identity, Brain paths or broker policy.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import json
from .bridge import Broker


class Session:
    def __init__(self, grant):
        self.grant=grant
        self.temporary=tempfile.TemporaryDirectory(prefix='urdyn-bridge-')
        self.root=Path(self.temporary.name)
        self.home=self.root/'home';self.home.mkdir(mode=0o700)
        (self.home/'work').mkdir();(self.home/'.codex').mkdir();(self.home/'.claude').mkdir()
        self.channel=self.root/'channel';self.channel.mkdir(mode=0o700)
        self.broker=Broker(grant,self.channel/'bridge.sock')
        self.used=False

    def command(self, argv, *, executable=None, credentials=()):
        bwrap=shutil.which('bwrap')
        if bwrap is None: raise RuntimeError('Bubblewrap isolation unavailable; launch refused')
        # Mount only program source, never its repository, .git, Brain or logs.
        source=Path(__file__).resolve().parents[1]
        mounts=[Path('/usr'),source,self.home,self.channel]
        runtime=Path(executable).resolve() if executable is not None else None
        program_mount=runtime.parent if runtime is not None and runtime.name=='codex' else runtime
        if program_mount is not None: mounts.append(program_mount)
        for credential,_ in credentials: mounts.append(Path(credential).resolve())
        protected=[Path(self.grant.brain_path).resolve(),Path(self.grant.archive_root).resolve()]
        for mount in mounts:
            if any(mount==p or mount.is_relative_to(p) or p.is_relative_to(mount) for p in protected):
                raise ValueError('protected data overlaps a sandbox mount')
        cmd=[bwrap,'--unshare-all','--share-net','--unshare-user','--disable-userns','--assert-userns-disabled',
             '--cap-drop','ALL','--new-session','--die-with-parent','--clearenv',
             '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib',
             '--symlink','usr/lib64','/lib64','--symlink','usr/sbin','/sbin',
             '--proc','/proc','--dev','/dev','--tmpfs','/tmp',
             '--ro-bind',str(source),'/opt/urdyn/urdyn',
             '--bind',str(self.home),'/home/agent','--ro-bind',str(self.channel),'/run/urdyn',
             '--setenv','HOME','/home/agent','--setenv','PATH','/usr/bin:/bin:/opt/client',
             '--setenv','USER','agent','--setenv','SHELL','/bin/bash','--setenv','LANG','C.UTF-8',
             '--setenv','PYTHONPATH','/opt/urdyn','--setenv','PYTHONDONTWRITEBYTECODE','1',
             '--setenv','CODEX_HOME','/home/agent/.codex','--setenv','CLAUDE_CONFIG_DIR','/home/agent/.claude',
             '--chdir','/home/agent/work']
        for path in ['/etc/resolv.conf','/etc/hosts','/etc/nsswitch.conf','/etc/ssl/certs']:
            if Path(path).exists():cmd+=['--ro-bind',path,path]
        if program_mount is not None:
            cmd+=['--ro-bind',str(program_mount),'/opt/client' if program_mount.is_dir() else '/opt/client/agent']
        for credential,relative in credentials:
            relative=Path(relative)
            if relative.is_absolute() or '..' in relative.parts or relative.parts[:1] not in [('.codex',),('.claude',)]:
                raise ValueError('credential target must be a client auth file')
            if str(relative) not in {'.codex/auth.json','.claude/.credentials.json'}:
                raise ValueError('only explicit authentication files may be mounted')
            cmd+=['--ro-bind',str(Path(credential).resolve()),'/home/agent/'+str(relative)]
        return cmd+['--',*argv]

    def run(self, argv, *, input=None, timeout=180, executable=None, credentials=()):
        if self.used:raise ValueError('one process tree per session')
        self.used=True
        command=self.command(argv,executable=executable,credentials=credentials)
        # close_fds is mandatory: no host directory/database/policy descriptors
        # may be inherited, even if a caller accidentally marked one inheritable.
        process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                 text=True,close_fds=True,start_new_session=True,env={'PATH':'/usr/bin:/bin'})
        try:
            self.broker.attach(process.pid)
            stdout,stderr=process.communicate(input=input,timeout=timeout)
            return subprocess.CompletedProcess(argv,process.returncode,stdout,stderr)
        except BaseException:
            try:process.kill()
            except ProcessLookupError:pass
            process.communicate()
            raise
        finally:self.broker.close()

    def close(self):
        self.broker.close()
        self.temporary.cleanup()

    def __enter__(self):return self
    def __exit__(self,*args):self.close()


def configure_client(session, client):
    """Configure only a fresh session home; return command and explicit auth mount."""
    program=shutil.which(client)
    if program is None:raise ValueError('requested client is unavailable')
    proxy=['/usr/bin/python3','-B','-m','urdyn.system.bridge_proxy']
    if client=='codex':
        config='[mcp_servers.urdyn]\ncommand = "/usr/bin/python3"\nargs = ["-B", "-m", "urdyn.system.bridge_proxy"]\nstartup_timeout_sec = 20\ntool_timeout_sec = 60\n[mcp_servers.urdyn.env]\nPYTHONPATH = "/opt/urdyn"\nPYTHONDONTWRITEBYTECODE = "1"\n'
        config='mcp_optional_startup_grace_ms = 0\n'+config
        for tool in session.broker.tools():
            config+=f'\n[mcp_servers.urdyn.tools.{tool["name"]}]\napproval_mode = "approve"\n'
        (session.home/'.codex/config.toml').write_text(config)
        argv=['/opt/client/codex','exec','--skip-git-repo-check','--ephemeral','--json','-s','read-only','-c','approval_policy="never"','-']
        auth=Path.home()/'.codex/auth.json';relative='.codex/auth.json'
    elif client=='claude':
        (session.home/'mcp.json').write_text(json.dumps({'mcpServers':{'urdyn':{'type':'stdio','command':proxy[0],'args':proxy[1:],
            'env':{'PYTHONPATH':'/opt/urdyn','PYTHONDONTWRITEBYTECODE':'1'}}}}))
        (session.home/'.claude.json').write_text(json.dumps({'hasCompletedOnboarding':True}))
        argv=['/opt/client/agent','--print','--verbose','--output-format','stream-json','--no-session-persistence',
              '--strict-mcp-config','--mcp-config','/home/agent/mcp.json','--tools','',
              '--allowedTools',*('mcp__urdyn__'+tool['name'] for tool in session.broker.tools())]
        auth=Path.home()/'.claude/.credentials.json';relative='.claude/.credentials.json'
    else:raise ValueError('supported clients are codex and claude')
    return argv,Path(program).resolve(),[(auth,relative)] if auth.is_file() else []


def main(argv=None):
    import argparse
    import stat
    from .bridge import Grant,parse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host-policy',type=Path,required=True)
    parser.add_argument('--client',choices=('codex','claude'),required=True)
    parser.add_argument('--prompt-file',type=Path,required=True)
    args=parser.parse_args(argv)
    fd=os.open(args.host_policy,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
            raise ValueError('host policy must be a private owner file')
        policy=parse(stream.read(65537))
    required={'brain_path','brain_id','archive_root','principal','owner','scope','project','operations'}
    if type(policy) is not dict or not required<=set(policy) or set(policy)-required-{'retrieval_profile','context_format','context_budget','profile_path'}:
        raise ValueError('exact host policy required')
    policy['brain_path']=Path(policy['brain_path']);policy['archive_root']=Path(policy['archive_root']);policy['operations']=frozenset(policy['operations'])
    if 'profile_path' in policy:policy['profile_path']=Path(policy['profile_path'])
    grant=Grant(**policy)
    with Session(grant) as session:
        command,program,credentials=configure_client(session,args.client)
        result=session.run(command,input=args.prompt_file.read_text(),executable=program,credentials=credentials,timeout=240)
    import sys
    sys.stdout.write(result.stdout);sys.stderr.write(result.stderr)
    return result.returncode


if __name__=='__main__':raise SystemExit(main())

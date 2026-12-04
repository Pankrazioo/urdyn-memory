"""Unprivileged MCP stdio relay: knows its session socket, no Brain or policy."""
import argparse
import socket
import sys


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket',default='/run/urdyn/bridge.sock')
    args=parser.parse_args(argv)
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as channel:
        channel.connect(args.socket)
        with channel.makefile('rb') as remote:
            while True:
                raw=sys.stdin.buffer.readline(65537)
                if not raw:return 0
                if len(raw)>65536:return 2
                channel.sendall(raw)
                # MCP notifications have no response. Parse only the ID to
                # preserve the request/response stream without inventing calls.
                import json
                try:notify=isinstance(json.loads(raw),dict) and 'id' not in json.loads(raw)
                except (ValueError,UnicodeError):notify=False
                if notify:continue
                reply=remote.readline(262145)
                if not reply or len(reply)>262144:return 2
                sys.stdout.buffer.write(reply);sys.stdout.buffer.flush()


if __name__=='__main__':raise SystemExit(main())

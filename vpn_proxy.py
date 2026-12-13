"""Loopback HTTPS CONNECT proxy that binds upstream sockets to VPN_INTERFACE."""
from __future__ import annotations
import select
import socket
import socketserver
import sys
import server as core

PROXY_HOST='127.0.0.1'
PROXY_PORT=8767

class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        client=self.request
        upstream=None
        try:
            client.settimeout(10)
            line=b''
            while not line.endswith(b'\r\n') and len(line)<4096:
                part=client.recv(1)
                if not part: return
                line+=part
            method,target,_=line.decode('ascii','replace').strip().split(' ',2)
            while True:
                header=client.recv(1)
                if not header: return
                buf=bytearray(header)
                while not buf.endswith(b'\r\n') and len(buf)<16384:
                    ch=client.recv(1)
                    if not ch: return
                    buf.extend(ch)
                if bytes(buf)==b'\r\n': break
            if method.upper()!='CONNECT':
                client.sendall(b'HTTP/1.1 405 Use CONNECT\r\nConnection: close\r\nContent-Length: 0\r\n\r\n'); return
            host,sep,port_text=target.rpartition(':')
            if not sep or not host or not port_text.isdigit():
                client.sendall(b'HTTP/1.1 400 Invalid target\r\nConnection: close\r\nContent-Length: 0\r\n\r\n'); return
            port=int(port_text)
            if not 1<=port<=65535: return
            upstream=core.routed_socket(host,port,timeout=15)
            client.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
            client.settimeout(None); upstream.settimeout(None)
            peers=[client,upstream]
            while True:
                readable,_,_=select.select(peers,[],[],60)
                if not readable: return
                for src in readable:
                    data=src.recv(65536)
                    if not data:return
                    dst=upstream if src is client else client
                    dst.sendall(data)
        except Exception as exc:
            print(f"VPN proxy upstream/tunnel error: {type(exc).__name__}: {exc}",file=sys.stderr,flush=True)
            try: client.sendall(b'HTTP/1.1 502 VPN route failed\r\nConnection: close\r\nContent-Length: 0\r\n\r\n')
            except Exception: pass
        finally:
            if upstream:
                try: upstream.close()
                except OSError: pass

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address=True
    daemon_threads=True


def start():
    server=Server((PROXY_HOST,PROXY_PORT),Handler)
    server.serve_forever()

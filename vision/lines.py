"""One JSON message per line, the wire of camd's socket (vision/camd_uds.py serves it, vision/remote.py speaks it). A leaf: the host's side imports
this without camd's camera stack."""

import json
import socket


def send(conn: socket.socket, msg: dict) -> None:
    """`msg` as one line."""
    conn.sendall((json.dumps(msg) + "\n").encode())

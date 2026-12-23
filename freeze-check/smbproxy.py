"""A stand-in for a network drive's cable: passes 127.0.0.1:8445 on to the real
file sharing port. While the file <flag> exists nothing passes, in either
direction, and the connection stays open: that is what a dead share looks like."""
import os
import socket
import sys
import threading
import time

FLAG = sys.argv[1]


def pump(a, b):
    try:
        while True:
            data = a.recv(1 << 16)
            if not data:
                break
            while os.path.exists(FLAG):
                time.sleep(0.05)
            b.sendall(data)
    except OSError:
        pass
    for s in (a, b):
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


srv = socket.create_server(("127.0.0.1", 8445))
print("proxy ready", flush=True)
while True:
    client, _ = srv.accept()
    while os.path.exists(FLAG):
        time.sleep(0.05)
    real = socket.create_connection(("127.0.0.1", 445))
    threading.Thread(target=pump, args=(client, real), daemon=True).start()
    threading.Thread(target=pump, args=(real, client), daemon=True).start()

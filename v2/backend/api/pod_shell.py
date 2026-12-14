"""Shell inside one pod, proof of concept.

Runs `kubectl exec -it <pod> -- /bin/sh` in a pseudo-terminal and relays bytes over a WebSocket.
Anything typed here runs inside the chosen container with that container's permissions, and the
kubeconfig's RBAC decides what kubectl may do. Safeguards:

- Only one pod per session; names are checked as Kubernetes names, and no shell string is built.
- Origin and Host must match the app's allowed hosts. Browsers do not apply CORS to WebSockets,
  so the Origin check is what stops another website from opening a shell.
- At most MAX_SESSIONS sessions at once, an idle timeout, and a total time limit.
- Start and end are logged. Keystrokes are not logged.
"""
import asyncio
import codecs
import fcntl
import json
import logging
import os
import pty
import signal
import struct
import subprocess
import termios
import time

log = logging.getLogger('dashboard.pod_shell')

MAX_SESSIONS = 2
IDLE_SECONDS = 15 * 60
MAX_SECONDS = 60 * 60
SHELL = '/bin/sh'
_active = 0


def exec_argv(kubectl, context, namespace, pod, container):
    """The kubectl command for one interactive shell. Every value was checked by the caller."""
    argv = [kubectl, '--context', context, '-n', namespace, 'exec', '-it', pod]
    if container:
        argv += ['-c', container]
    return argv + ['--', SHELL]


def _set_size(fd, rows, cols):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))


async def serve(websocket, argv, label):
    """Attach one WebSocket to one process. Client messages are JSON:
    {"type": "input", "data": "..."} or {"type": "resize", "cols": n, "rows": n}."""
    global _active
    if _active >= MAX_SESSIONS:
        await websocket.close(code=1013, reason='Too many shell sessions are open.')
        return
    _active += 1
    master, slave = pty.openpty()
    try:
        proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave,
                                start_new_session=True, close_fds=True)
    except OSError:
        os.close(master)
        os.close(slave)
        _active -= 1
        await websocket.close(code=1011, reason='kubectl could not start.')
        return
    os.close(slave)
    await websocket.accept()
    log.info('pod shell start %s', label)

    loop = asyncio.get_running_loop()
    chunks = asyncio.Queue()
    decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')

    def on_readable():
        try:
            data = os.read(master, 4096)
        except OSError:  # the process exited and the pty closed
            data = b''
        chunks.put_nowait(data)

    loop.add_reader(master, on_readable)

    async def pump_out():
        while True:
            data = await chunks.get()
            if not data:
                tail = decoder.decode(b'', final=True)
                if tail:
                    await websocket.send_text(tail)
                await websocket.send_text('\r\n[session ended]\r\n')
                return
            text = decoder.decode(data)
            if text:
                await websocket.send_text(text)

    async def pump_in():
        while True:
            message = await asyncio.wait_for(websocket.receive_text(), timeout=IDLE_SECONDS)
            try:
                payload = json.loads(message)
            except ValueError:
                continue
            if not isinstance(payload, dict):
                continue
            if payload.get('type') == 'input' and isinstance(payload.get('data'), str):
                os.write(master, payload['data'].encode('utf-8')[:4096])
            elif payload.get('type') == 'resize':
                cols = min(max(int(payload.get('cols', 80)), 10), 500)
                rows = min(max(int(payload.get('rows', 24)), 5), 200)
                _set_size(master, rows, cols)

    tasks = [asyncio.create_task(pump_out()), asyncio.create_task(pump_in())]
    reason = 'closed'
    try:
        done, pending = await asyncio.wait(tasks, timeout=MAX_SECONDS, return_when=asyncio.FIRST_COMPLETED)
        if not done:
            reason = 'time limit reached'
        elif tasks[1] in done and tasks[1].exception() is not None:
            reason = 'client disconnected or idle timeout'
    finally:
        for task in tasks:
            task.cancel()
        loop.remove_reader(master)
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        os.close(master)
        _active -= 1
        log.info('pod shell end %s reason=%s', label, reason)
        try:
            await websocket.close()
        except Exception:
            pass

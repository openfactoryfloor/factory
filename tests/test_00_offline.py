"""THE SUITE NEVER LEAVES THIS MACHINE. Every test runs against made-up GitHub and AWS; none may open a connection to,
or look up the name of, anything but this machine itself.

Discovery (`python -m unittest discover -s tests`) imports the test modules in the order of their names, every one
of them before any test runs, and this one's name comes first: so importing it puts the guard in place for the
whole run. From then on, in this process:

    socket.getaddrinfo            for a name or address that is not this machine's own
    socket.gethostbyname          the same
    socket.gethostbyname_ex       the same
    socket.getnameinfo            for an address that is not this machine's own
    socket.gethostbyaddr          for a name or address that is not this machine's own
    socket.getfqdn                the same (with no name, or this machine's: answered with its own name, nothing looked up)
    socket.socket.connect         to an address that is not this machine's own (a file's own socket is local)
    socket.socket.connect_ex      the same
    socket.socket.sendto          the same (a datagram sent without connecting first: UDP, a name lookup by hand)
    socket.socket.sendmsg         the same, when it names an address (a datagram, as sendto)

raise OffTheMachine, and each attempt is written down (BLOCKED) with the test it happened in. An attempt is a
failure even when the code that made it swallows the error: after each test, one that made any attempt has a
failure added to it, naming what it tried to reach; and one of the last modules the run imports
(tests/test_zz_offline.py) fails if any attempt was made at all, in a test or out of one (a thread left running).

Loopback (127.0.0.0/8, ::1, `localhost`) and the unspecified address stay allowed: some tests start a server on
this machine and talk to it. A test run on its own (`python -m unittest tests.test_x`) without this module is not
guarded, and neither is a process a test starts (`subprocess`): they are given no network to reach by the fixtures,
and are not checked here. (Guarding a module run on its own would mean each test module importing this one: no
helper is imported by most of them, so it is not done.)"""
import ipaddress
import socket
import sys
import threading
import unittest

BLOCKED = []                     # (what was called, what it was asked to reach, the test it happened in, or None)
LOCAL_NAMES = ("localhost", "localhost.localdomain", "")
_lock, _now = threading.Lock(), [None]


class OffTheMachine(OSError):
    """A test tried to reach something that is not this machine."""


def local(host) -> bool:
    """Is this name or address this machine's own?"""
    if host is None:
        return True
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    host = str(host).strip().strip("[]").split("%")[0].lower()
    if host in LOCAL_NAMES:
        return True
    try:
        found = ipaddress.ip_address(host)
    except ValueError:
        return False
    found = getattr(found, "ipv4_mapped", None) or found
    return found.is_loopback or found.is_unspecified


def _refuse(what: str, target) -> None:
    with _lock:
        BLOCKED.append((what, repr(target)[:200], _now[0]))
    raise OffTheMachine(f"A test tried to reach {target!r} ({what}): the suite never leaves this machine.")


_getaddrinfo, _connect, _connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex
_gethostbyname, _gethostbyname_ex, _getnameinfo, _sendto = socket.gethostbyname, socket.gethostbyname_ex, socket.getnameinfo, socket.socket.sendto
_gethostbyaddr, _getfqdn, _sendmsg = socket.gethostbyaddr, socket.getfqdn, getattr(socket.socket, "sendmsg", None)


def getaddrinfo(host, *args, **kwargs):
    if not local(host):
        _refuse("getaddrinfo", host)
    return _getaddrinfo(host, *args, **kwargs)


def gethostbyname(host):
    if not local(host):
        _refuse("gethostbyname", host)
    return _gethostbyname(host)


def gethostbyname_ex(host):
    if not local(host):
        _refuse("gethostbyname_ex", host)
    return _gethostbyname_ex(host)


def getnameinfo(address, flags):
    if not local(address[0] if isinstance(address, tuple) and address else address):
        _refuse("getnameinfo", address)
    return _getnameinfo(address, flags)


def gethostbyaddr(host):
    if not local(host):
        _refuse("gethostbyaddr", host)
    return _gethostbyaddr(host)


def getfqdn(name=""):
    # (The standard one asks gethostbyaddr, above, for the name it is given, or for this machine's own name when
    # it is given none or an unspecified address. This machine's own is answered with its name, and nothing looked
    # up: it is not off the machine, and looking it up could be.)
    if not isinstance(name, str) or name.strip() in ("", "0.0.0.0", "::"):
        return socket.gethostname()
    if not local(name):
        _refuse("getfqdn", name)
    return _getfqdn(name)


def _target(sock, address):
    """The host a socket's address names, or None for one that is local by its kind (a file's own socket)."""
    if getattr(socket, "AF_UNIX", None) is not None and sock.family == socket.AF_UNIX:
        return None
    return address[0] if isinstance(address, tuple) and address else address


def connect(self, address):
    if not local(_target(self, address)):
        _refuse("connect", address)
    return _connect(self, address)


def connect_ex(self, address):
    if not local(_target(self, address)):
        _refuse("connect_ex", address)
    return _connect_ex(self, address)


def sendto(self, data, *rest):
    address = rest[-1] if rest else None                 # sendto(data, address) or sendto(data, flags, address)
    if not local(_target(self, address)):
        _refuse("sendto", address)
    return _sendto(self, data, *rest)


def sendmsg(self, buffers, *rest):
    address = rest[2] if len(rest) >= 3 else None       # sendmsg(buffers, ancdata, flags, address): a connected socket names none
    if address is not None and not local(_target(self, address)):
        _refuse("sendmsg", address)
    return _sendmsg(self, buffers, *rest)


def install() -> None:
    socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex = getaddrinfo, connect, connect_ex
    socket.gethostbyname, socket.gethostbyname_ex, socket.getnameinfo, socket.socket.sendto = gethostbyname, gethostbyname_ex, getnameinfo, sendto
    socket.gethostbyaddr, socket.getfqdn = gethostbyaddr, getfqdn
    if _sendmsg is not None:
        socket.socket.sendmsg = sendmsg
    if getattr(unittest.TestCase.run, "offline", False):
        return
    run = unittest.TestCase.run

    def guarded(self, result=None):
        with _lock:
            before, _now[0] = len(BLOCKED), self.id()
        try:
            return run(self, result)
        finally:
            with _lock:
                made, _now[0] = BLOCKED[before:], None
            if made and result is not None:
                try:
                    raise AssertionError("This test tried to reach something off this machine (and the error may have been swallowed): "
                                         + "; ".join(f"{what} {target}" for what, target, _ in made))
                except AssertionError:
                    result.addFailure(self, sys.exc_info())
    guarded.offline = True
    unittest.TestCase.run = guarded


install()


class TheGuard(unittest.TestCase):
    def test_reaching_off_the_machine_is_refused_and_written_down(self):
        before = len(BLOCKED)
        try:
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.addCleanup(udp.close)
            tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.addCleanup(tcp.close)
            attempts = (lambda: socket.create_connection(("192.0.2.1", 9), timeout=1), lambda: socket.getaddrinfo("api.github.com", 443),
                        lambda: tcp.connect_ex(("198.51.100.7", 80)),
                        lambda: socket.gethostbyname("api.github.com"), lambda: socket.gethostbyname_ex("api.github.com"),
                        lambda: socket.getnameinfo(("192.0.2.1", 443), 0), lambda: udp.sendto(b"x", ("192.0.2.1", 53)),
                        lambda: udp.sendto(b"x", 0, ("198.51.100.7", 53)), lambda: udp.sendmsg([b"x"], [], 0, ("192.0.2.1", 53)),
                        lambda: socket.gethostbyaddr("192.0.2.1"), lambda: socket.gethostbyaddr("api.github.com"), lambda: socket.getfqdn("api.github.com"),
                        lambda: socket.getfqdn("192.0.2.1"))
            for attempt in attempts:
                with self.assertRaises(OffTheMachine):
                    attempt()
            self.assertEqual(len(BLOCKED), before + len(attempts))
            # (create_connection looks the address up first: that is where it is stopped)
            self.assertEqual([what for what, _, _ in BLOCKED[before:]], ["getaddrinfo", "getaddrinfo", "connect_ex", "gethostbyname", "gethostbyname_ex", "getnameinfo", "sendto", "sendto",
                                                                   "sendmsg", "gethostbyaddr", "gethostbyaddr", "getfqdn", "getfqdn"])
        finally:
            with _lock:
                del BLOCKED[before:]                     # (this test's own attempts are the point of it)

    def test_this_machine_is_allowed(self):
        server = socket.create_server(("127.0.0.1", 0))
        try:
            self.assertEqual(socket.gethostbyname("127.0.0.1"), "127.0.0.1")
            self.assertEqual(socket.gethostbyname_ex("localhost")[0].lower().startswith("localhost"), True)
            socket.getnameinfo(("127.0.0.1", 80), socket.NI_NUMERICHOST | socket.NI_NUMERICSERV)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as there, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as here:
                there.bind(("127.0.0.1", 0))
                here.sendto(b"x", there.getsockname())
                here.sendto(b"x", 0, there.getsockname())
                here.sendmsg([b"x"], [], 0, there.getsockname())
                here.connect(there.getsockname())
                here.sendmsg([b"x"])                     # (connected: it names no address)
            self.assertEqual(socket.gethostbyaddr("127.0.0.1")[2], ["127.0.0.1"])
            self.assertTrue(socket.getfqdn("127.0.0.1"))
            self.assertEqual(socket.getfqdn(), socket.gethostname())      # this machine's own name: nothing looked up
            with socket.create_connection(server.getsockname(), timeout=2):
                pass
            self.assertTrue(all(local(one) for one in ("localhost", "127.0.0.1", "127.8.9.1", "::1", "[::1]", "0.0.0.0", None, "::ffff:127.0.0.1")))
            self.assertFalse(any(local(one) for one in ("api.github.com", "192.0.2.1", "10.0.0.1", "::ffff:192.0.2.1", "localhost.example.com")))
        finally:
            server.close()


if __name__ == "__main__":
    unittest.main()

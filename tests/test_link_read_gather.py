"""A read that ends mid-frame takes the rest of the frame with it (#634): a USB CDC port hands over 64 bytes at a time."""

import os

import pytest

from host.link.linkio import SerialTransport


class Packets:
    """A port whose reads each hand over the next packet, on an fd that is always readable."""

    def __init__(self, fd: int, packets: list[bytes]):
        self.fd, self.packets = fd, packets

    def fileno(self) -> int:
        return self.fd

    @property
    def in_waiting(self) -> int:
        return len(self.packets[0]) if self.packets else 0

    def read(self, n: int) -> bytes:
        return self.packets.pop(0) if n and self.packets else b""


@pytest.fixture
def readable():
    r, w = os.pipe()
    os.write(w, b"x")
    yield r
    os.close(r)
    os.close(w)


def test_a_read_ending_mid_frame_takes_the_next_packet(readable):
    tp = SerialTransport.over(Packets(readable, [b"\x05ab", b"cd\x00"]), "/dev/stub")
    assert tp.read(0.0) == b"\x05abcd\x00"


def test_a_read_ending_on_a_frame_boundary_is_returned_at_once(readable):
    port = Packets(readable, [b"\x03ab\x00", b"\x03cd\x00"])
    assert SerialTransport.over(port, "/dev/stub").read(0.0) == b"\x03ab\x00"
    assert port.packets == [b"\x03cd\x00"]


def test_a_frame_of_three_packets_comes_over_successive_reads_with_no_byte_lost(readable):
    """One gather takes one more packet (a frame of 3+ packets ends in a later read): the reads together hold every byte once, in order, and the last ends on the delimiter."""
    packets = [b"\x09ab", b"cd", b"ef\x00"]
    tp = SerialTransport.over(Packets(readable, list(packets)), "/dev/stub")
    got, reads = b"", 0
    while got[-1:] != b"\x00" and reads < 5:
        got += tp.read(0.0)
        reads += 1
    assert got == b"".join(packets) and reads == 2

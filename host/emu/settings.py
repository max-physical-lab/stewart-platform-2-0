"""The drives' settings page for the C co-simulation (controller-g474 §6 step 2): a CWorld whose SERVO42Ds answer the
config reads (0x00 code [sub]) and writes (0x8C 0x82 0x83 0x96 0x95 0x4A 0x01) from registers that start at the factory's
values, and that, in the factory's ack mode (0x8C = 01 01), say a command is done with frames nobody asked for after each
F5 (servo42d-model §1: the frames that collide with the polling on a bus). Everything else is the Drive model's."""

from __future__ import annotations

from host.emu.world import World as CWorld

FACTORY = {  # (code, sub) -> the bytes its read answers after the code
    (0x8C, None): b"\x01\x01",
    (0x82, None): b"\x07",
    (0x83, None): b"\x03\x20",
    (0x96, 0): b"\x00\x20\x00\x00",
    (0x96, 1): b"\x00\x08\x00\x00",
    (0x95, None): b"\x00\x00\x40",
    (0x4A, None): b"\x01",
}
WRITES = {
    0x8C: (1, 3),
    0x82: (1, 2),
    0x83: (1, 3),
    0x95: (1, 4),
    0x4A: (1, 2),
    0x96: (2, 6),
}  # code: the bytes of the frame that are the value


class SettingsWorld(CWorld):
    """refuse: {(leg, code)}: that drive answers the write of that code with status 0. regs: per leg, a dict that may be given
    (a drive that keeps what a previous boot wrote)."""

    def __init__(self, *a, refuse=(), regs=None, **k):
        super().__init__(*a, **k)
        self.refuse = set(refuse)
        self.regs = regs if regs is not None else [dict(FACTORY) for _ in range(6)]
        self.unsolicited = [0] * 6  # frames a drive sent that no request of the firmware asked for
        self.writes = [0] * 6  # settings written, by leg

    def _ack_mode(self, leg: int) -> bool:
        return self.regs[leg][(0x8C, None)] != b"\x00\x00"

    def at_drive(self, leg: int, d: bytes):
        code, dv = d[0], self.p.drives[leg]
        if code == 0x34:  # a follow fault's diagnosis IO read (fw_boot.c): no input wired in the sim
            return lambda ta: dv.request(ta, self.reply(leg, b"\x34\x00"))
        if code == 0x40:
            return lambda ta: dv.request(
                ta, self.reply(leg, b"\x40\x12\x01\x00\x09")
            )  # a real drive's: 40 12 01 00 09 + crc
        if code == 0x00 and d[1] != 0x9D:
            key = (d[1], d[2] if d[1] == 0x96 else None)
            val = self.regs[leg].get(key, b"\xff\xff")
            return lambda ta: dv.request(ta, self.reply(leg, bytes([d[1]]) + val))
        if code in WRITES or code == 0x01:

            def write(ta, code=code):
                ok = (
                    (leg, code) not in self.refuse
                )  # (what it answers; a drive still powering up, or with no supply, keeps nothing: drivelink.py TAKES)
                if code == 0x01:
                    dv.request(ta, self.reply(leg, bytes([0x01, d[1], int(ok)])))
                    return
                if ok and dv.takes("setting"):
                    a, b = WRITES[code]
                    self.regs[leg][(code, d[1] if code == 0x96 else None)] = bytes(d[a:b])
                    self.writes[leg] += 1
                dv.request(ta, self.reply(leg, bytes([code, 2 if code == 0x83 and ok else int(ok)])))

            return write
        inner = super().at_drive(leg, d)
        if code != 0xF5:
            return inner

        def f5(ta):
            inner(ta)
            if self._ack_mode(leg) and dv.takes("f5"):  # "run started" and "run done" the firmware never asked for
                self.unsolicited[leg] += 2
                self.reply(leg, b"\xf5\x01")(ta + 2e-4)
                self.reply(leg, b"\xf5\x02")(ta + 5e-3)

        return f5

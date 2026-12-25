"""LAB: host.server whose runner loop comes round late while Balance runs, by a seeded draw of gaps (LATE_MED, LATE_P95, LATE_MAX in ms of link time; LATE_MED empty: punctual). LATE_TTL (s): the time a target holds before the daemon brakes (rtrun.POSE_TTL_S), for the runs without that brake. Nothing else is changed."""

import math
import os
import random
import time

from host.served import rtrun


class Dropped(Exception):
    pass


MED = os.environ.get("LATE_MED")
SCALE = float(os.environ.get("LATE_SCALE", "1"))
if ttl := os.environ.get("LATE_TTL"):
    rtrun.POSE_TTL_S = float(ttl)
if MED:
    mu, top = math.log(float(MED)), float(os.environ["LATE_MAX"])
    sigma = (math.log(float(os.environ["LATE_P95"])) - mu) / 1.645
    draw = random.Random(int(os.environ.get("LATE_SEED", "1")))
    cls = next(c for c in vars(rtrun).values() if isinstance(c, type) and "forward_mode" in vars(c))
    plain = cls.forward_mode

    def forward_mode(self):
        balancing = "alance" in type(self.host.mode).__name__ or getattr(self.host.mode, "label", "") == "balance"
        if os.environ.get(
            "LATE_ONLY_SENDS"
        ):  # the law runs on time, and only its targets come late: those between two arrivals are never sent
            client, now = self.machine.client, time.monotonic()
            if balancing and client is not None and now < self.__dict__.get("lab_next", 0.0):
                send = client.send_pose_target

                def drop(*a, **k):
                    raise Dropped

                client.send_pose_target = drop
                try:
                    plain(self)
                except Dropped:
                    pass
                finally:
                    client.send_pose_target = send
                return
            plain(self)
            self.lab_next = now + min(top, math.exp(draw.gauss(mu, sigma))) / 1e3 / SCALE - 0.5 / rtrun.SYNC_HZ
            return
        plain(self)
        if balancing:
            gap = min(top, math.exp(draw.gauss(mu, sigma))) / 1e3
            time.sleep(max(0.0, gap - 1.0 / rtrun.SYNC_HZ) / SCALE)

    cls.forward_mode = forward_mode

if __name__ == "__main__":
    from host.server import main

    main()

"""host/session/policy.py CERTIFY_S: how long one certification call's worker may say nothing before it is called stuck (120 s,
the worker's own cold start included; a walk that tells its progress runs as long as it needs, #416). The script's limit and the client's start budget are derived from it, so a change
here moves all three together."""

from host.session import policy
from host.client import api
from host.served import realscripts


def test_the_certify_limit_is_120_s_and_what_reads_it_follows():
    assert policy.CERTIFY_S == 120.0
    assert realscripts.LIMIT == policy.CERTIFY_S  # one call, one limit (realscripts.py: f.result(LIMIT))
    assert api.START == 2 * policy.CERTIFY_S + 15.0  # two certifications and the first frame

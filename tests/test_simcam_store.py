import logging

from host.served import simcam


def test_a_calibration_store_that_cannot_be_read_is_logged_with_its_path(tmp_path, caplog):
    bad = tmp_path / "cal.json"
    bad.write_text("{not json", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="host.served.simcam"):
        assert simcam.calibration_store(bad) == {}
    [rec] = caplog.records
    assert rec.levelno == logging.WARNING
    assert str(bad) in rec.getMessage()


def test_an_absent_calibration_store_is_the_plain_no_store_case_and_logs_nothing(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="host.served.simcam"):
        assert simcam.calibration_store(tmp_path / "absent.json") == {}
    assert caplog.records == []

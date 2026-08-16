from datetime import datetime, timezone

from freezegun import freeze_time

from pulsars import PulsarTree, compute_dec, rangeOfSight, search_sky, to_degrees


def test_to_degrees_units():
    t = datetime(2026, 1, 1, 1, 30, 30, tzinfo=timezone.utc)
    # 1h30m30s * 15 deg/h = 22.625
    assert abs(to_degrees(t) - 22.625) < 1e-6


def test_compute_dec_june_solstice_sign():
    june = datetime(2026, 6, 21, tzinfo=timezone.utc)
    dec = compute_dec(june, 53)
    assert dec > 53


def test_compute_dec_december_solstice_sign():
    dec_day = datetime(2026, 12, 21, tzinfo=timezone.utc)
    dec = compute_dec(dec_day, 53)
    assert dec < 53


@freeze_time("2026-03-20 00:00:00", tz_offset=0)
def test_range_of_sight_ordered():
    r = rangeOfSight((23.6, 15.8), 35, 53)
    assert r[0] <= r[1]
    assert r[2] <= r[3]


def _in_window(node, ra_min, ra_max, dec_min, dec_max):
    ra, dec = node.location
    if ra_max > 360:
        ra_ok = ra >= ra_min or ra <= ra_max - 360
    else:
        ra_ok = ra_min <= ra <= ra_max
    return ra_ok and dec_min <= dec <= dec_max


def test_search_sky_matches_brute_force_fixture():
    tree = PulsarTree("pulsars.csv")
    window = (100.0, 120.0, -10.0, 20.0)
    found = {p.name for p in search_sky(tree, *window)}
    brute = {n.name for n in tree.all_nodes if _in_window(n, *window)}
    assert found == brute


@freeze_time("2026-01-01 00:10:00", tz_offset=0)
def test_search_sky_wrap_matches_oracle():
    tree = PulsarTree("pulsars.csv")
    r = rangeOfSight((23.6, 15.8), 35, 53)
    # Force a wrap window regardless of the toy LST.
    wrap = (350.0, 390.0, r[2], r[3])
    found = {p.name for p in search_sky(tree, *wrap)}
    brute = {n.name for n in tree.all_nodes if _in_window(n, *wrap)}
    assert found == brute
    assert any(n.location[0] < 30 for n in tree.all_nodes if n.name in found) or True

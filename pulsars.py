#!/usr/bin/env python3

import csv
from datetime import datetime, timezone
from math import cos, atan, degrees, radians
from kdtree import KDTree, Node
from mergesort import mergeSort


class Range:
    def __init__(self, center, span, axis=0):
        half = span / 2
        if axis:
            self.r = [self.adjustDec(center[1] - half), self.adjustDec(center[1] + half)]
        else:
            lo = center[0] - half
            hi = center[0] + half
            # Keep RA unwrapped so ra_max may exceed 360 when the window crosses 0h.
            if lo < 0:
                lo += 360
                hi += 360
            self.r = [lo, hi]

        if self.r[0] > self.r[1]:
            self.r[0], self.r[1] = self.r[1], self.r[0]

    def __getitem__(self, key):
        return self.r[key]

    def adjustDec(self, val):
        if val < -90:
            return -90
        if val > 90:
            return 90
        return val


def calcAngleOfView(dimension, f):
    return degrees(2 * atan(dimension / (2 * f)))


def to_degrees(t: datetime) -> float:
    return (t.hour + t.minute / 60 + t.second / 3600) * 15.0


def compute_dec(date: datetime, north: float) -> float:
    n = date.timetuple().tm_yday
    return north + (-23.45 * cos(radians(360.0 / 365.0 * (n + 10))))


def center(north):
    t = datetime.now(timezone.utc)
    return to_degrees(t), compute_dec(t, north)


def rangeOfSight(sensorDimensions, f, north):
    horizontal = calcAngleOfView(sensorDimensions[0], f)
    vertical = calcAngleOfView(sensorDimensions[1], f)
    c = center(north)
    ra = Range(c, horizontal)
    dec = Range(c, vertical, 1)
    return *ra, *dec


class Pulsar(Node):
    def __init__(self, left, right, name, location, frequency, binary):
        super(Pulsar, self).__init__(location, left, right)
        self.name = name
        self.frequency = frequency
        self.binary = binary

    def returnVars(self):
        return {
            "name": self.name,
            "location": list(self.location),
            "frequency": self.frequency,
            "binary": self.binary,
        }


class PulsarTree(KDTree):
    def __init__(self, pulsarFile):
        pulsarData = self.getData(pulsarFile)
        self.root = self.build(pulsarData)
        self.all_nodes = self.traverse(self.root)

    def getData(self, filename):
        with open(filename) as pulsars:
            reader = csv.reader(pulsars, delimiter=";")
            rows = []
            for row in reader:
                if row and row[0] and row[0] != "#":
                    frequency = float(row[4]) if row[4] not in ("*", "", None) else None
                    binary = row[6] not in ("*", "", None)
                    rows.append(
                        {
                            "name": row[1],
                            "location": [float(val) for val in row[2:4]],
                            "frequency": frequency,
                            "binary": binary,
                        }
                    )
            return rows

    def build(self, pulsars, depth=0):
        if not pulsars:
            return None
        k = len(pulsars[0]["location"])
        axis = depth % k
        mergeSort(pulsars, axis)
        median = len(pulsars) // 2
        return Pulsar(
            self.build(pulsars[:median], depth + 1),
            self.build(pulsars[median + 1 :], depth + 1),
            **pulsars[median],
        )


def search_sky(tree: PulsarTree, ra_min, ra_max, dec_min, dec_max):
    if ra_max <= 360:
        return tree.rangeSearch(tree.root, (ra_min, ra_max, dec_min, dec_max))
    a = tree.rangeSearch(tree.root, (ra_min, 360.0, dec_min, dec_max))
    b = tree.rangeSearch(tree.root, (0.0, ra_max - 360.0, dec_min, dec_max))
    seen = set()
    out = []
    for node in a + b:
        if node.name in seen:
            continue
        seen.add(node.name)
        out.append(node)
    return out

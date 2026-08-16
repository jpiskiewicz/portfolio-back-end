#!/usr/bin/env python3

class Node:
    def __init__(self, location, left, right):
        self.location = location
        self.left = left
        self.right = right

class KDTree:
    def min(self, x):
        if x.left:
            return self.min(x.left)
        return x

    def max(self, x):
        if x.right:
            return self.max(x.right)
        return x

    def isContainedEntirelyInBranch(self, x, range):
        max = self.max(x).location
        min = self.min(x).location
        if min[0] >= range[0] and min[1] >= range[2] and max[0] <= range[1] and max[1] <= range[3]:
            return True
        else:
            return False

    def isIntersectingWithBranch(self, x, range):
        max = self.max(x).location
        min = self.min(x).location
        if range[0] > max[0] or range[1] < min[0] or range[2] > max[1] or range[3] < min[1]:
            return False
        else:
            return True

    def traverse(self, x):
        members = []
        if x:
            members += self.traverse(x.left)
            members.append(x)
            members += self.traverse(x.right)
        return members

    def rangeSearch(self, x, range, depth=0):
        results = []
        if x is None:
            return results
        if (
            range[0] <= x.location[0] <= range[1]
            and range[2] <= x.location[1] <= range[3]
        ):
            results.append(x)
        axis = depth % 2
        lo, hi = (range[0], range[1]) if axis == 0 else (range[2], range[3])
        val = x.location[axis]
        if x.left and lo <= val:
            results += self.rangeSearch(x.left, range, depth + 1)
        if x.right and hi >= val:
            results += self.rangeSearch(x.right, range, depth + 1)
        return results

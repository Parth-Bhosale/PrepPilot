import sys


def main():
    data = sys.stdin.read().split()
    n, target = int(data[0]), int(data[1])
    seen = {}
    for i in range(n):
        value = int(data[2 + i])
        if target - value in seen:
            print(seen[target - value], i)
            return
        seen[value] = i


main()

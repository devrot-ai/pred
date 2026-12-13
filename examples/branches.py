"""Seed a small family of synthetic refund runs in a chosen SQLite database."""

import argparse

from aegis.demo import Sandbox


def seed(path):
    demo = Sandbox(path)
    root = demo.start("receipt")
    recovery = demo.replay(root["id"], 3, 30)
    demo.replay(root["id"], 2, 7)
    demo.replay(recovery["id"], 2, 14)
    current = demo.replay(recovery["id"], 2, 10)
    print("Open Branches on run", current["id"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="aegis.sqlite3")
    seed(parser.parse_args().db)

"""Refresh persisted status, risk, health, and snapshot data for a project."""

import argparse

from app.graph.refresh import refresh_project


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=int, required=True)
    arguments = parser.parse_args()
    summary = refresh_project(arguments.project_id)
    print(summary)


if __name__ == "__main__":
    main()

"""Recover assignments for Jira issues linked to an approved project plan.

Run from the project root with:
    python -m scripts.recover_assignments --project-id 1
    python -m scripts.recover_assignments --project-id 1 --apply
"""

import argparse
import json

from app.graph.recovery import recover_assignments


def main() -> None:
	"""Parse recovery options and print the resulting assignment report."""
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--project-id", type=int, required=True)
	parser.add_argument(
		"--apply",
		action="store_true",
		help="apply assignments to Jira (default: dry run)",
	)
	args = parser.parse_args()

	result = recover_assignments(args.project_id, apply=args.apply)
	print(json.dumps(result, indent=2))


if __name__ == "__main__":
	main()

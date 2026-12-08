#!/usr/bin/env python3
"""Keep the human Evaluation Hub role aligned with the current Dataverse tables."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from setup_agent_dataverse_user import (  # noqa: E402
    assign_privileges,
    create_role,
    find_role,
    load_env,
    privilege_ids,
    role_privilege_ids,
    root_business_unit,
)
from setup_evaluation_dataverse import build_tables  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=".env")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--role-name")
    args = parser.parse_args()

    env = load_env(Path(args.env))
    prefix = (env.get("PUBLISHER_PREFIX") or "").strip()
    solution = (env.get("SOLUTION_NAME") or "").strip()
    if not prefix or not solution:
        raise SystemExit("PUBLISHER_PREFIX and SOLUTION_NAME are required.")
    role_name = (
        args.role_name
        or env.get("EVALUATION_HUB_ROLE_NAME")
        or f"{solution} Evaluation Hub User"
    )
    table_names = [table["logical"] for table in build_tables(prefix)]
    wanted = privilege_ids(table_names)
    business_unit = root_business_unit()
    role_id = find_role(role_name, business_unit)
    missing: list[str] = []
    if not role_id:
        missing.append(f"create role '{role_name}'")
    elif not set(wanted).issubset(role_privilege_ids(role_id)):
        missing.append(f"align {len(wanted)} table privileges")
    if args.check:
        if missing:
            print("MISSING:")
            for item in missing:
                print(f"  - {item}")
            return 3
        print(f"OK: '{role_name}' has all {len(wanted)} evaluation-hub privileges.")
        return 0
    if not role_id:
        role_id = create_role(role_name, business_unit, solution)
        print(f"  + role '{role_name}' created")
    if not set(wanted).issubset(role_privilege_ids(role_id)):
        assign_privileges(role_id, wanted)
        print(f"  + {len(wanted)} privileges applied to '{role_name}'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

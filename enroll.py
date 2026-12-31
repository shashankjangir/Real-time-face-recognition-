"""Add or remove people from the command line. The People page does the same with more checks."""
import argparse
import sys

from src.database import close_db_manager, get_db_manager
from src.enroll import enroll_from_image_file, enroll_synthetic_people


def delete(db, wanted):
    """Delete by roll number, or by name when only one person has it."""
    try:
        person = db.people.by_roll(wanted)
    except ValueError:
        person = None
    matches = [person] if person else db.people.named(wanted)
    if not matches:
        print(f"[ERROR] No one with the roll number or name '{wanted}'.")
        return 1
    if len(matches) > 1:
        rolls = ', '.join(match['roll_number'] or 'no roll number' for match in matches)
        print(f"[ERROR] {len(matches)} people are named '{wanted}'. Use a roll number: {rolls}")
        return 1
    try:
        db.people.delete(matches[0]['id'])
    except ValueError as exc:
        print(f'[ERROR] {exc}')
        return 1
    print(f"[OK] Deleted {matches[0]['name']} and their face data. Access history and original photos are kept.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Add or remove people")
    parser.add_argument("--name", help="Name of the person")
    parser.add_argument("--roll", help="Roll number of the person")
    parser.add_argument("--image", help="Photo with exactly one face")
    parser.add_argument("--yes", action="store_true", help="Save even if the face looks like someone else")
    parser.add_argument("--delete", metavar="ROLL_OR_NAME", help="Delete a person and all their stored face data")
    parser.add_argument("--synthetic", type=int, default=0, metavar="N", help="Add N made-up people (test databases only)")
    args = parser.parse_args(argv)
    db = get_db_manager()
    try:
        if args.delete:
            return delete(db, args.delete)
        if args.synthetic > 0:
            print(f"[OK] Added {enroll_synthetic_people(args.synthetic, db)} made-up people to {db.db_file}.")
            return 0
        if args.name and args.roll and args.image:
            return 0 if enroll_from_image_file(args.image, args.name, args.roll, db, args.yes) else 1
        parser.print_help()
        return 2
    finally:
        close_db_manager()


if __name__ == '__main__':
    sys.exit(main())

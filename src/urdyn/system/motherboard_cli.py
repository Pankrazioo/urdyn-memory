"""`urdyn motherboard`: create and maintain the single user/organization profile.

The profile is the Motherboard *base* (who the user is, their devices,
projects, systems and vocabulary). It lives outside every Brain. Output is
JSON; the caller acting as owner is the local host user, as for every host
policy file (trusted, not authenticated).
"""
import argparse
import json
from pathlib import Path
import sys

from .motherboard_profile import KINDS, SUBJECTS, MotherboardProfile


def _out(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def _parser():
    parser = argparse.ArgumentParser(prog='urdyn motherboard', description=__doc__)
    parser.add_argument('--profile', type=Path, required=True, help='Motherboard profile file (outside any Brain)')
    sub = parser.add_subparsers(dest='command', required=True)
    init = sub.add_parser('init', help='Create the profile for one person or organization')
    init.add_argument('--owner', required=True, help='Host principal allowed to declare and review')
    init.add_argument('--kind', choices=sorted(SUBJECTS), default='person')
    init.add_argument('--name', required=True, help='Name of the person or organization')
    intro = sub.add_parser('introduce', help='Declare confirmed entities from a JSON introduction file')
    intro.add_argument('--as', dest='principal', required=True)
    intro.add_argument('file', type=Path, help='JSON list of {name, kind, aliases, description}')
    add = sub.add_parser('add', help='Declare one confirmed entity')
    add.add_argument('--as', dest='principal', required=True)
    add.add_argument('name')
    add.add_argument('--kind', choices=sorted(KINDS), default='other')
    add.add_argument('--alias', action='append', default=[])
    add.add_argument('--description', default='')
    alias = sub.add_parser('alias', help='Add confirmed aliases to an entity')
    alias.add_argument('--as', dest='principal', required=True)
    alias.add_argument('entity_id')
    alias.add_argument('aliases', nargs='+')
    review = sub.add_parser('review', help='Confirm or reject a proposed entity')
    review.add_argument('--as', dest='principal', required=True)
    review.add_argument('entity_id')
    review.add_argument('decision', choices=('confirm', 'reject'))
    show = sub.add_parser('list', help='List entities')
    show.add_argument('--status', choices=('confirmed', 'proposed', 'rejected'))
    resolve = sub.add_parser('resolve', help='Show which entities a text refers to')
    resolve.add_argument('text')
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == 'init':
            profile = MotherboardProfile.create(args.profile, owner=args.owner, subject_kind=args.kind,
                                                subject_name=args.name)
            _out(dict(profile=str(profile.path), owner=profile.owner, subject_kind=profile.subject_kind))
            return 0
        profile = MotherboardProfile(args.profile, read_only=args.command in {'list', 'resolve'})
        if args.command == 'introduce':
            entities = json.loads(args.file.read_text(encoding='utf-8'))
            if isinstance(entities, dict):
                entities = entities.get('entities')
            if not isinstance(entities, list):
                raise ValueError('introduction must be a list of entities or {"entities": [...]}')
            _out(dict(entity_ids=profile.introduce(args.principal, entities)))
        elif args.command == 'add':
            _out(dict(entity_ids=profile.introduce(args.principal, [dict(
                name=args.name, kind=args.kind, aliases=args.alias, description=args.description)], source='dialogue')))
        elif args.command == 'alias':
            profile.add_aliases(args.principal, args.entity_id, args.aliases)
            _out(dict(entity_id=args.entity_id, added=args.aliases))
        elif args.command == 'review':
            profile.review(args.principal, args.entity_id, approve=args.decision == 'confirm')
            _out(dict(entity_id=args.entity_id, status='confirmed' if args.decision == 'confirm' else 'rejected'))
        elif args.command == 'list':
            _out(profile.entities(status=args.status))
        else:
            names = {e['entity_id']: e['name'] for e in profile.entities()}
            _out([dict(m, names=[names[i] for i in m['entity_ids']]) for m in profile.resolve(args.text)])
        return 0
    except (OSError, ValueError, PermissionError) as error:
        sys.stderr.write(json.dumps(dict(error=type(error).__name__, message=str(error))) + '\n')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

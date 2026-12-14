"""Small read-only scientific terminal program, also executed in the pinned image."""
import argparse
import csv
from decimal import Decimal
import json
import os
from pathlib import Path


def summary(rows, group, value):
    if group not in rows.fieldnames or value not in rows.fieldnames:
        raise ValueError("unknown group or numeric field")
    totals = {}
    for row in rows:
        key = row[group]
        count, total = totals.get(key,(0,Decimal(0)))
        number = Decimal(row[value])
        if not number.is_finite():
            raise ValueError("nonfinite input")
        totals[key] = count + 1, total + number
    if len(totals) > 64:
        raise ValueError("group limit exceeded")
    return [{"group":k,"rows":n,"sum":str(v)} for k,(n,v) in totals.items()]


def main():
    parser = argparse.ArgumentParser(prog="sciauto-csv")
    commands = parser.add_subparsers(dest="operation",required=True)
    commands.add_parser("fields")
    aggregate = commands.add_parser("summary")
    aggregate.add_argument("--group",required=True)
    aggregate.add_argument("--sum",required=True)
    args = parser.parse_args()
    with next(Path.cwd().glob("*.csv")).open(encoding="utf-8-sig",newline="") as stream:
        rows = csv.DictReader(stream,strict=True)
        result = {"fields":rows.fieldnames}
        if args.operation == "summary":
            result["groups"] = summary(rows,args.group,args.sum)
    print(json.dumps(dict(result,pid=os.getpid(),cwd=os.getcwd()),allow_nan=False))


if __name__ == "__main__":
    main()

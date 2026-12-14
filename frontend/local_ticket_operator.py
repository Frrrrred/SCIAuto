"""Send a reply from the current user's local support inbox."""
import argparse
import base64
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from local_backend import Library
from local_ticket_threads import append
from local_tickets import FILE_LIMIT, MAX_FILES


def attachment(path):
    with path.open("rb") as stream:
        data=stream.read(FILE_LIMIT+1)
    if len(data)>FILE_LIMIT:
        raise ValueError("附件超过 10 MiB")
    return {"name":path.name,"data":base64.b64encode(data).decode("ascii")}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library",type=Path,required=True)
    parser.add_argument("--project",required=True)
    parser.add_argument("--ticket",required=True)
    parser.add_argument("--intent",required=True,help="32 lowercase hexadecimal characters; reuse on retry")
    parser.add_argument("--text",default="")
    parser.add_argument("--attachment",type=Path,action="append",default=[])
    parser.add_argument("--status",choices=("open","closed"),required=True)
    args=parser.parse_args()
    if len(args.attachment)>MAX_FILES:
        parser.error("每条回复最多 5 个附件")
    lib=Library(args.library.resolve(strict=True),[])
    files=[attachment(path) for path in args.attachment]
    print(json.dumps(append(lib,args.project,args.ticket,args.intent,args.text,files,"admin",args.status)))


if __name__ == "__main__":
    main()


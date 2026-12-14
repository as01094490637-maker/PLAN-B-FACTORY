"""Explicit local operator CLI. Each approval is a separate intentional command."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["prepare","activate","sync","prepare-return","return"])
    parser.add_argument("--port",type=int,default=18000)
    parser.add_argument("--verification-result",type=Path)
    parser.add_argument("--run-id",type=UUID)
    parser.add_argument("--approval-id",type=UUID)
    parser.add_argument("--revision",type=int)
    args=parser.parse_args()
    if args.action=="prepare":
        if not args.verification_result:
            parser.error("--verification-result required")
        result=json.loads(args.verification_result.read_text(encoding="utf-8-sig"))
        if result.get("eligible") is not True:
            raise ValueError("Cannot prepare a failed report")
        body={k:v for k,v in result["selection"].items() if k!="purpose"}
        body.update(verification_directory=result["verification_directory"],expected_revision=result["expected_revision"])
    else:
        if args.run_id is None or args.revision is None:
            parser.error("--run-id and --revision required")
        body={"run_id":str(args.run_id),"expected_revision":args.revision}
        if args.action in {"activate", "return"}:
            if args.approval_id is None:
                parser.error("--approval-id required")
            body["approval_id"]=str(args.approval_id)
    req=Request(f"http://127.0.0.1:{args.port}/internal/recovery/{args.action}",data=json.dumps(body).encode(),
        headers={"Authorization":"Bearer "+os.environ["PBF_RECOVERY_OPERATOR_TOKEN"],"Content-Type":"application/json"},method="POST")
    try:
        with urlopen(req,timeout=120) as response:
            print(response.read(131072).decode("utf8"))
        return 0
    except HTTPError as exc:
        print(exc.read(131072).decode("utf8"))
        return 1


if __name__=="__main__":
    raise SystemExit(main())

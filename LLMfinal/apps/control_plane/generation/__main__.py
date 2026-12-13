"""Explicit-mode, source-only generation job. Does not change gateway recovery state."""

from __future__ import annotations

import argparse
import json
import os
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import ValidationError

from .client import FakeAdapter, LiveAdapter, RecordedAdapter
from .pipeline import GenerationPipeline
from .storage import ArtifactStore, load_recorded_exchange
from .types import GenerationError, JobLimits, ModelAdapter, Pricing
from .validation import load_context

ROOT = Path(__file__).resolve().parents[3]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["FAKE", "RECORDED", "LIVE"], required=True)
    parser.add_argument("--backend", choices=["openai", "ollama"], default="openai")
    parser.add_argument("--profile", choices=["canonical", "compact-local-v1"], default="canonical")
    parser.add_argument("--allow-local", action="store_true")
    parser.add_argument("--model-digest")
    parser.add_argument("--compact-prompt-version")
    parser.add_argument("--registry-root", type=Path, required=True)
    parser.add_argument("--run-id", type=UUID, required=True)
    parser.add_argument("--bundle-sha256", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output-root", type=Path, default=ROOT / "generation_workspace")
    parser.add_argument("--job-id", type=UUID)
    parser.add_argument("--exchange", type=Path, action="append", default=[])
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--budget-usd", type=Decimal)
    parser.add_argument("--pricing-version")
    parser.add_argument("--input-per-million", type=Decimal)
    parser.add_argument("--cached-per-million", type=Decimal)
    parser.add_argument("--output-per-million", type=Decimal)
    args = parser.parse_args(argv)
    try:
        if args.profile == "compact-local-v1" and args.mode == "LIVE" and args.backend != "ollama":
            raise GenerationError("COMPACT_PROFILE_MISMATCH")
        output = args.output_root.absolute()
        if not any(
            output.resolve().is_relative_to((ROOT / name).resolve())
            for name in ("generation_workspace", "tmp")
        ):
            raise GenerationError("OUTPUT_ROOT_NOT_ALLOWED")
        if len(args.exchange) > 6:
            raise GenerationError("TOO_MANY_EXCHANGES")
        context = load_context(args.registry_root, args.run_id, args.bundle_sha256)
        pricing = None
        adapter: ModelAdapter
        limits = JobLimits()
        if args.mode == "LIVE" and args.backend == "ollama":
            if not args.allow_local or args.allow_live or args.exchange:
                raise GenerationError("LOCAL_OPT_IN_REQUIRED")
            if any(
                value is not None
                for value in (
                    args.budget_usd,
                    args.pricing_version,
                    args.input_per_million,
                    args.cached_per_million,
                    args.output_per_million,
                )
            ):
                raise GenerationError("LOCAL_PRICING_NOT_APPLICABLE")
            from .ollama import OllamaAdapter

            adapter = OllamaAdapter(args.model, expected_model_digest=args.model_digest)
            limits = JobLimits(request_timeout_seconds=240)
        elif args.mode == "LIVE":
            if args.allow_local or args.model_digest is not None:
                raise GenerationError("BACKEND_OPTIONS_MISMATCH")
            if not args.allow_live or args.exchange:
                raise GenerationError("LIVE_OPT_IN_REQUIRED")
            if (
                args.budget_usd is None
                or args.pricing_version is None
                or any(
                    value is None
                    for value in (
                        args.input_per_million,
                        args.cached_per_million,
                        args.output_per_million,
                    )
                )
            ):
                raise GenerationError("LIVE_BUDGET_AND_PRICING_REQUIRED")
            pricing = Pricing(
                model=args.model,
                version=args.pricing_version,
                input_per_million=args.input_per_million,
                cached_per_million=args.cached_per_million,
                output_per_million=args.output_per_million,
            )
            limits = JobLimits(max_cost_usd=args.budget_usd)
            key = os.environ.get("OPENAI_API_KEY")
            if not key:
                raise GenerationError("OPENAI_API_KEY_MISSING")
            adapter = LiveAdapter(key)
        else:
            if (
                args.allow_live
                or args.allow_local
                or args.backend != "openai"
                or args.model_digest is not None
                or not args.exchange
            ):
                raise GenerationError("OFFLINE_EXCHANGES_REQUIRED")
            exchanges = [load_recorded_exchange(path) for path in args.exchange]
            adapter = (
                FakeAdapter([exchange.reply for exchange in exchanges])
                if args.mode == "FAKE"
                else RecordedAdapter(exchanges)
            )
        store = ArtifactStore(output, args.run_id, args.job_id or uuid4())
        report = GenerationPipeline(
            adapter, args.model, limits=limits, pricing=pricing, profile=args.profile,
            compact_prompt_version=args.compact_prompt_version,
        ).run(context, store)
        print(
            json.dumps(
                {
                    "job_id": str(report.job_id),
                    "run_id": str(report.run_id),
                    "mode": report.mode.value,
                    "status": report.status,
                    "failure_code": report.failure_code,
                    "calls": len(report.calls),
                    "verification_status": report.verification_status,
                    "report_path": str(store.path / "report.json"),
                },
                ensure_ascii=True,
            )
        )
        return 0 if report.status == "GENERATED" else 1
    except GenerationError as error:
        print(json.dumps({"status": "REJECTED", "error_code": error.code, "mode": args.mode}))
    except (ValueError, OSError, ValidationError):
        print(
            json.dumps(
                {"status": "REJECTED", "error_code": "INVALID_JOB_CONFIGURATION", "mode": args.mode}
            )
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
